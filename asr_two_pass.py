"""Local two-pass ASR. SenseVoice previews; a bounded worker refines finalized VAD segments.

Qwen runs in an isolated, already-installed MLX environment. It never downloads weights.
Failure of the refinement worker preserves first-pass text and does not stop capture.
A missing or broken Qwen environment at startup degrades to SenseVoice-only instead of
falling back to the streaming engine; only missing SenseVoice/VAD models abort init.
"""
import json
import os
from pathlib import Path
import queue
import selectors
import subprocess
import sys
import tempfile
import threading
import time

# 热词文件只喂流式引擎（companion.make_recognizer）；两遍模式不加载它。
HOTWORDS_FILE = Path(__file__).resolve().parent / 'hotwords.txt'

# Silero VAD 切段参数（秒）。静音默认 0.8s：换气级停顿（约 0.3–0.5s）不再把
# 连续讲课切碎成独立段落，句间停顿才成段；细分场景可在 config.json 调低。
VAD_PARAM_SPEC = (
    # (状态键, 配置键, 默认值, 下限, 上限)
    ('threshold', 'asr_vad_threshold', .5, .01, .99),
    ('min_silence_sec', 'asr_vad_silence_sec', .8, .2, 3.0),
    ('min_speech_sec', 'asr_vad_min_speech_sec', .3, .1, 2.0),
    ('max_speech_sec', 'asr_vad_max_speech_sec', 25.0, 5.0, 30.0),
)


def parse_vad_params(cfg):
    """从 config 读取 VAD 切段参数；非法值直接抛错（run_asr 在回退 try 之外调用），不静默回退。"""
    params = {}
    for name, key, default, low, high in VAD_PARAM_SPEC:
        raw = cfg.get(key, default)
        if isinstance(raw, bool):
            raise ValueError('配置 %s 必须是 %s–%s 之间的数字。' % (key, low, high))
        try:
            value = float(raw)
        except (TypeError, ValueError):
            raise ValueError('配置 %s=%r 不是数字。' % (key, raw))
        if not low <= value <= high:  # NaN 与任何数比较均为 False，一并被拒
            raise ValueError('配置 %s=%s 超出允许范围 [%s, %s]。' % (key, value, low, high))
        params[name] = value
    return params


class Refiner:
    # 段落变长（静音 0.8s 切段）后二遍更易触碰超时；一次超时会关闭 refiner
    # 并让整节课降级单遍，故从 8s 放宽到 15s。
    def __init__(self, python, model, timeout=15):
        if not Path(python).is_file() or not (Path(model) / "weights.safetensors").is_file():
            raise FileNotFoundError("本地第二遍识别环境不完整")
        self.timeout = timeout
        self.directory = tempfile.TemporaryDirectory(prefix='lecture-refine-')
        env = dict(os.environ, HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1', TOKENIZERS_PARALLELISM='false')
        self.proc = None
        self.selector = selectors.DefaultSelector()
        try:
            self.proc = subprocess.Popen([str(python), '-u', __file__, '--worker', str(model)],
                                         stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL, text=True, env=env)
            self.selector.register(self.proc.stdout, selectors.EVENT_READ)
            if self.receive(20).get('ready') is not True:
                raise RuntimeError('第二遍识别未就绪')
        except Exception:
            self.close()
            raise

    def receive(self, timeout):
        if not self.selector.select(timeout):
            raise TimeoutError('第二遍识别超时')
        line = self.proc.stdout.readline()
        if not line:
            raise RuntimeError('第二遍识别进程已退出')
        value = json.loads(line)
        if value.get('error'):
            raise RuntimeError(value['error'])
        return value

    def transcribe(self, samples):
        import numpy as np
        path = Path(self.directory.name) / 'segment.npy'
        try:
            np.save(path, samples, allow_pickle=False)
            self.proc.stdin.write(json.dumps({'path': str(path)}) + '\n')
            self.proc.stdin.flush()
            return self.receive(self.timeout).get('text', '').strip()
        finally:
            path.unlink(missing_ok=True)

    def close(self):
        if self.proc:
            if self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait()
            for pipe in (self.proc.stdin, self.proc.stdout):
                if pipe:
                    try:
                        pipe.close()
                    except OSError:
                        pass
        self.selector.close()
        self.directory.cleanup()


class RefinementQueue:
    """At most two waiting audio segments; overload falls back without blocking capture."""
    def __init__(self, refiner, commit, warn, should_refine=lambda _: True):
        self.refiner, self.commit, self.warn = refiner, commit, warn
        self.should_refine = should_refine
        self.error = None
        self.queue = queue.Queue(maxsize=2)
        self.thread = threading.Thread(target=self._work, name='lecture-refinement', daemon=True)
        self.thread.start()

    def submit(self, line_id, text, samples):
        try:
            self.queue.put_nowait((line_id, text, samples))
        except queue.Full:
            self.commit(text, line_id=line_id)
            self.warn('增强识别繁忙，已保留即时转写。')

    def cancel(self, line_id):
        with self.queue.mutex:
            before = len(self.queue.queue)
            self.queue.queue = type(self.queue.queue)(item for item in self.queue.queue if item is None or item[0] != line_id)
            self.queue.unfinished_tasks -= before-len(self.queue.queue)
            if not self.queue.unfinished_tasks: self.queue.all_tasks_done.notify_all()
            self.queue.not_full.notify_all()

    def _work(self):
        enabled = self.refiner is not None
        while True:
            item = self.queue.get()
            try:
                if item is None:
                    return
                line_id, first, samples = item
                if not self.should_refine(line_id): continue
                text = first
                if enabled:
                    try:
                        text = self.refiner.transcribe(samples) or first
                    except Exception:
                        enabled = False
                        self.refiner.close()
                        self.refiner = None
                        self.warn('增强识别暂不可用，已保留即时转写；下节课将重试。')
                self.commit(text, line_id=line_id)
            except Exception as exc:
                self.error = exc
            finally:
                self.queue.task_done()

    def close(self):
        self.queue.join()
        self.queue.put(None)
        self.thread.join()
        if self.refiner:
            self.refiner.close()
        if self.error:
            raise self.error


class TwoPassASR:
    def __init__(self, cfg, threads=4):
        import sherpa_onnx
        root = Path(cfg.get('asr_models_dir') or Path.home() / 'Library/Application Support/录音工坊/models')
        for relative in ('sense-voice/model.int8.onnx', 'sense-voice/tokens.txt', 'vad/silero_vad.onnx'):
            if not (root / relative).is_file():
                raise FileNotFoundError('本地识别模型不完整')
        self.cfg = cfg
        self.sherpa = sherpa_onnx
        self.sense = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=str(root / 'sense-voice/model.int8.onnx'), tokens=str(root / 'sense-voice/tokens.txt'),
            language='auto', use_itn=True, num_threads=threads)
        vad_cfg = sherpa_onnx.VadModelConfig()
        vad_cfg.sample_rate = 16000
        vad_cfg.num_threads = 1
        vad_cfg.silero_vad.model = str(root / 'vad/silero_vad.onnx')
        self.vad_params = parse_vad_params(cfg)
        vad_cfg.silero_vad.threshold = self.vad_params['threshold']
        vad_cfg.silero_vad.min_silence_duration = self.vad_params['min_silence_sec']
        vad_cfg.silero_vad.min_speech_duration = self.vad_params['min_speech_sec']
        vad_cfg.silero_vad.max_speech_duration = self.vad_params['max_speech_sec']
        self.vad_cfg = vad_cfg
        self.vad = sherpa_onnx.VoiceActivityDetector(vad_cfg, buffer_size_in_seconds=60)
        self.refiner = None
        self.warning = ''
        self.hotwords_note = ('两遍模式未加载热词文件（热词仅作用于流式引擎）。'
                              if HOTWORDS_FILE.is_file() else '')
        python = Path(cfg.get('asr_refine_python') or Path.home() / 'ZCodeProject/ZCode Test/recording-studio/.venv-mlx/bin/python3')
        try:
            self.refiner = Refiner(python, root / 'qwen3-asr-mlx-8bit')
        except Exception as exc:
            # 二遍环境缺失/损坏时保住完好的 SenseVoice 首遍：降级为单遍继续，
            # 不再抛错整体回退流式引擎；原因经 self.warning 由 run() 写入 STATE.note。
            self.refiner = None
            self.warning = '增强识别暂不可用，已保留 SenseVoice 即时转写（单遍）：%s' % str(exc)[:80]

    def recognize(self, samples):
        stream = self.sense.create_stream()
        stream.accept_waveform(16000, samples)
        self.sense.decode_stream(stream)
        return stream.result.text.strip()

    def run(self, source, engine, throttle=False):
        import numpy as np
        warning = lambda text: engine.STATE.update(note=text)
        refiner = RefinementQueue(self.refiner, engine.commit_text, warning, engine.can_refine)
        engine.REFINEMENT_QUEUE = refiner
        note = '；'.join(part for part in (self.warning, self.hotwords_note) if part)
        engine.STATE.update(engine='SenseVoice 即时转写＋Qwen3-ASR 句末校正' if self.refiner else 'SenseVoice 即时转写',
                            status='running', note=note,
                            vad=dict(self.vad_params))
        vad = self.vad
        pending = np.empty(0, dtype=np.float32)
        history = np.empty(0, dtype=np.float32)
        timeline_base = engine.RECORDER.samples_seen
        sample_count = 0
        active_start = None
        preview_at = 0
        last_end = 0
        paused = False

        def drain():
            nonlocal active_start, last_end
            while not vad.empty():
                seg = vad.front
                samples = np.array(seg.samples, dtype=np.float32)
                segment_start = seg.start
                last_end = segment_start + len(samples)
                vad.pop()
                first = self.recognize(samples)
                if first:
                    line_id = engine.commit_text(first, provisional=True, audio=engine.RECORDER.spans(timeline_base+segment_start, timeline_base+last_end))
                    refiner.submit(line_id, first, samples)
                active_start = None
                engine.STATE.update(partial='')

        def flush():
            nonlocal pending
            if len(pending):
                vad.accept_waveform(np.pad(pending, (0, 512-len(pending))))
                pending = np.empty(0, dtype=np.float32)
            vad.flush()
            drain()

        try:
            for chunk in source:
                if engine.STOP['flag']:
                    break
                if engine.PAUSE['flag']:
                    if not paused:
                        flush()
                        paused = True
                        engine.STATE.update(status='paused', partial='')
                    continue
                if paused:
                    # A new VAD timeline prevents pre-pause audio entering the next sentence.
                    vad = self.sherpa.VoiceActivityDetector(self.vad_cfg, buffer_size_in_seconds=60)
                    pending = np.empty(0, dtype=np.float32)
                    history = np.empty(0, dtype=np.float32)
                    timeline_base = engine.RECORDER.samples_seen
                    sample_count = last_end = preview_at = 0
                    active_start = None
                    paused = False
                    engine.STATE.update(status='running')
                engine.RECORDER.write(chunk)
                chunk = np.asarray(chunk, dtype=np.float32)
                pending = np.concatenate((pending, chunk))
                history = np.concatenate((history, chunk))[-16000*30:]
                while len(pending) >= 512:
                    vad.accept_waveform(pending[:512])
                    pending = pending[512:]
                    sample_count += 512
                    drain()
                    if vad.is_speech_detected() and active_start is None:
                        active_start = max(last_end, sample_count - 8000)
                if active_start is not None and sample_count - preview_at >= 19200:
                    # Decode the growing utterance at most every 1.2 audio seconds.
                    end = len(history)-len(pending)
                    length = min(sample_count-active_start, end)
                    if length >= 16000:
                        preview = self.recognize(history[end-length:end])
                        engine.STATE.update(partial=preview)
                        preview_at = sample_count
                if throttle:
                    time.sleep(len(chunk)/16000)
            flush()
        finally:
            # Release microphone before waiting for the bounded refinement queue.
            try:
                if hasattr(source, 'close'):
                    source.close()
            finally:
                try:
                    refiner.close()
                finally:
                    engine.REFINEMENT_QUEUE = None
                engine.STATE.update(partial='')
        engine.STATE.update(status='stopped', elapsed=engine.fmt_elapsed())


def worker(model):
    import contextlib
    import numpy as np
    # Third-party progress output must never contaminate the JSON protocol.
    output = sys.stdout
    with contextlib.redirect_stdout(sys.stderr):
        from mlx_qwen3_asr import Session
        session = Session(model=str(Path(model).resolve()), tokenizer_model=str(Path(model).resolve()))
    print(json.dumps({'ready': True}), file=output, flush=True)
    for line in sys.stdin:
        try:
            samples = np.load(json.loads(line)['path'], allow_pickle=False)
            with contextlib.redirect_stdout(sys.stderr):
                result = session.transcribe(samples, language=None, return_chunks=True,
                                            return_timestamps=False, diarize=False)
            if any(part.get('truncated') for part in result.chunks or []):
                raise RuntimeError('识别输出被截断')
            reply = {'text': result.text}
        except Exception as exc:
            reply = {'error': str(exc)[:160]}
        print(json.dumps(reply, ensure_ascii=False), file=output, flush=True)


if __name__ == '__main__' and len(sys.argv) == 3 and sys.argv[1] == '--worker':
    worker(sys.argv[2])
