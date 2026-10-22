import importlib.util
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock

from asr_two_pass import RefinementQueue, TwoPassASR

ROOT = Path(__file__).resolve().parents[1]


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
