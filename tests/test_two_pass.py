import importlib.util
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

import asr_two_pass
from asr_two_pass import RefinementQueue, TwoPassASR

ROOT = Path(__file__).resolve().parents[1]


def build_two_pass(tmp, refiner, cfg=None, sherpa=None):
    """伪造三个模型文件与 sherpa_onnx，构造走完初始化的 TwoPassASR。"""
    root = Path(tmp) / 'models'
    for relative in ('sense-voice/model.int8.onnx', 'sense-voice/tokens.txt', 'vad/silero_vad.onnx'):
        p = root / relative
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b'fake')
    sherpa = sherpa or Mock()
    options = {'asr_models_dir': str(root)}
    options.update(cfg or {})
    with patch.dict(sys.modules, {'sherpa_onnx': sherpa}), \
            patch.object(asr_two_pass, 'Refiner', refiner):
        return TwoPassASR(options)


def fake_engine():
    engine = Mock()
    engine.STOP = {'flag': False}
    engine.PAUSE = {'flag': False}
    engine.RECORDER.samples_seen = 0
    return engine


def engine_update(engine, key):
    for call in engine.STATE.update.call_args_list:
        if key in call.kwargs:
            return call.kwargs[key]
    return None


class TwoPassTests(unittest.TestCase):
    def test_revision_preserves_identity_updates_review_and_persisted_notes(self):
        spec = importlib.util.spec_from_file_location('two_pass_companion', ROOT/'companion.py')
        c = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(c)
        with tempfile.TemporaryDirectory() as tmp:
            c.DATA_DIR = Path(tmp)
            c.NOTES_DIR = Path(tmp)/'notes'
            c.REC_DIR = Path(tmp)/'recordings'
            c.SAVE['flag'] = True
            c.GLOSSARY = c.load_glossary()
            c._BOX = c.CardBox(600)
            line_id = c.commit_text('预训练初稿', provisional=True)
            first = c.STATE.delta()
            original_time = first['lines'][0]['t']
            self.assertEqual(c.pending_chars(), 0)
            self.assertEqual(first['cards'], [])
            review = c.add_review({'line_id': line_id})
            c.commit_text('预训练和梯度下降。', line_id=line_id)
            delta = c.STATE.delta(c.SESSION_ID, first['next_line'], first['revision'])
            self.assertEqual(delta['lines'], [])
            self.assertEqual(len(delta['updated_lines']), 1)
            line = delta['updated_lines'][0]
            self.assertEqual(line['id'], line_id)
            self.assertEqual(line['t'], original_time)
            self.assertFalse(line['provisional'])
            self.assertEqual(line['first_pass_text'], '预训练初稿')
            self.assertIn('梯度下降', c.build_notes_markdown())
            self.assertIn('梯度下降', c.transcript_path().read_text())
            self.assertEqual(c.STATE.snapshot()['reviews'][0]['context'], line['text'])
            self.assertEqual(c.STATE.snapshot()['reviews'][0]['id'], review['id'])
            self.assertTrue(c.STATE.snapshot()['cards'])
            self.assertEqual(c.STATE.delta(c.SESSION_ID, 1, delta['revision'])['updated_lines'], [])
            self.assertIsNone(c.commit_text('不能写入不存在的行', line_id=99))
            self.assertEqual(len(c.STATE.snapshot()['lines']), 1)

    def test_refinement_failure_preserves_all_first_pass_lines(self):
        refiner = Mock()
        refiner.transcribe.side_effect = TimeoutError('timeout')
        commits, warnings = [], []
        work = RefinementQueue(refiner, lambda text, line_id: commits.append((line_id, text)), warnings.append)
        work.submit(1, '首句', [0])
        work.submit(2, '次句', [0])
        work.close()
        self.assertEqual(sorted(commits), [(1, '首句'), (2, '次句')])
        self.assertEqual(refiner.transcribe.call_count, 1)
        self.assertTrue(warnings)
        self.assertFalse(work.thread.is_alive())

    def test_queue_overload_does_not_block_capture(self):
        entered, release = threading.Event(), threading.Event()
        def refine(_):
            entered.set()
            release.wait(2)
            return '校正'
        refiner = Mock(); refiner.transcribe.side_effect = refine
        commits, warnings = [], []
        work = RefinementQueue(refiner, lambda text, line_id: commits.append((line_id, text)), warnings.append)
        try:
            work.submit(1, '一', [0])
            self.assertTrue(entered.wait(1))
            work.submit(2, '二', [0]); work.submit(3, '三', [0])
            start = time.monotonic()
            work.submit(4, '四', [0])
            self.assertLess(time.monotonic()-start, .2)
            self.assertIn((4, '四'), commits)
            self.assertTrue(warnings)
        finally:
            release.set(); work.close()
        self.assertEqual(sorted(i for i, _ in commits), [1, 2, 3, 4])

    def test_commit_failure_is_reported_without_deadlocking_shutdown(self):
        def fail(*args, **kwargs):
            raise OSError('disk full')
        work = RefinementQueue(None, fail, lambda _: None)
        work.submit(1, '不能保存', [0])
        with self.assertRaisesRegex(OSError, 'disk full'):
            work.close()
        self.assertFalse(work.thread.is_alive())

    def test_missing_models_fail_before_native_model_load(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileNotFoundError):
                TwoPassASR({'asr_models_dir': tmp})

    def test_vad_params_default_to_anti_fragmentation_silence(self):
        # LC-009：默认静音切段 0.4 → 0.8 秒防细碎；其余默认不变。
        params = asr_two_pass.parse_vad_params({})
        self.assertEqual(params, {'threshold': .5, 'min_silence_sec': .8,
                                  'min_speech_sec': .3, 'max_speech_sec': 25.0})

    def test_vad_params_configurable_and_applied_to_vad(self):
        cfg = {'asr_vad_threshold': 0.7, 'asr_vad_silence_sec': 1.2,
               'asr_vad_min_speech_sec': 0.5, 'asr_vad_max_speech_sec': 20}
        with tempfile.TemporaryDirectory() as tmp:
            sherpa = Mock()
            with patch.dict(sys.modules, {'sherpa_onnx': sherpa}), \
                    patch.object(asr_two_pass, 'Refiner', Mock()):
                runner = build_two_pass(tmp, Mock(), cfg=cfg, sherpa=sherpa)
        self.assertEqual(runner.vad_params['min_silence_sec'], 1.2)
        vad_cfg = sherpa.VoiceActivityDetector.call_args[0][0]
        self.assertEqual(vad_cfg.silero_vad.threshold, 0.7)
        self.assertEqual(vad_cfg.silero_vad.min_silence_duration, 1.2)
        self.assertEqual(vad_cfg.silero_vad.min_speech_duration, 0.5)
        self.assertEqual(vad_cfg.silero_vad.max_speech_duration, 20)

    def test_vad_params_reject_invalid_values(self):
        for bad in ({'asr_vad_silence_sec': True},           # 布尔不是数字
                    {'asr_vad_silence_sec': 'abc'},          # 非数字
                    {'asr_vad_silence_sec': 0.05},           # 低于下限
                    {'asr_vad_max_speech_sec': 99},          # 高于上限
                    {'asr_vad_threshold': float('nan')}):    # NaN
            with self.assertRaises(ValueError):
                asr_two_pass.parse_vad_params(bad)

    def test_run_records_effective_vad_params_in_state(self):
        # 生效参数随 STATE 落盘到课堂 JSON，便于事后分析各节课切分行为。
        with tempfile.TemporaryDirectory() as tmp:
            runner = build_two_pass(tmp, Mock())
        engine = fake_engine()
        runner.run([], engine)
        self.assertEqual(engine_update(engine, 'vad'),
                         {'threshold': .5, 'min_silence_sec': .8,
                          'min_speech_sec': .3, 'max_speech_sec': 25.0})

    def test_refiner_init_failure_degrades_to_sense_voice_only(self):
        broken = Mock(side_effect=RuntimeError('第二遍识别环境不可用'))
        with tempfile.TemporaryDirectory() as tmp:
            hotwords = Path(tmp) / 'hotwords.txt'
            hotwords.write_text('测试热词\n', encoding='utf-8')
            with patch.object(asr_two_pass, 'HOTWORDS_FILE', hotwords):
                runner = build_two_pass(tmp, broken)   # 不再抛 RuntimeError 整体回退
        self.assertIsNone(runner.refiner)
        self.assertIn('SenseVoice 即时转写', runner.warning)
        self.assertIn('第二遍识别环境不可用', runner.warning)
        engine = fake_engine()
        runner.run([], engine)
        self.assertEqual(engine_update(engine, 'engine'), 'SenseVoice 即时转写')
        note = engine_update(engine, 'note') or ''
        self.assertIn('第二遍识别环境不可用', note)
        self.assertIn('两遍模式未加载热词文件', note)

    def test_refiner_init_success_keeps_two_pass_label_and_hotwords_hint(self):
        ok = Mock()
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(asr_two_pass, 'HOTWORDS_FILE', Path(tmp) / 'absent.txt'):
                runner = build_two_pass(tmp, ok)
        self.assertIsNotNone(runner.refiner)
        self.assertEqual(runner.warning, '')
        engine = fake_engine()
        runner.run([], engine)
        self.assertEqual(engine_update(engine, 'engine'), 'SenseVoice 即时转写＋Qwen3-ASR 句末校正')
        note = engine_update(engine, 'note') or ''
        self.assertNotIn('两遍模式未加载热词文件', note)
        self.assertNotIn('增强识别暂不可用', note)
