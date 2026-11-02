#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
lecture-companion —— 课堂实时转写 + 难点概念即时提示

流程：麦克风/音频文件 → 本地流式识别（sherpa-onnx）→ 逐句提交
      → ① 本地术语词典实时匹配出概念卡片
      → ② 可选接入 LLM（GLM 等）圈出难点并给通俗解释
      → 本地网页实时展示（支持 iPad 同 Wi-Fi 同屏）
      → 课后自动生成 Markdown 笔记

常用命令：
  python companion.py                                  # 麦克风模式（先跑 bash setup.sh）
  python companion.py --capture ffmpeg --ffmpeg-device 0
  python companion.py --source file --file fixtures/sample.wav --no-llm
"""
import argparse
import copy
import glob
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import traceback
import wave
import uuid
from urllib.parse import urlparse, parse_qs
import learning
import reporting
import transcript_tools
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE = Path(__file__).resolve().parent
DATA_DIR = None  # Native service can separate writable data from bundled resources.
STATIC = BASE / "static"
NOTES_DIR = BASE / "notes"
REC_DIR = BASE / "recordings"
T0 = time.time()
STOP = {"flag": False}
PAUSE = {"flag": False}
# 暂停期间不计入课堂计时（total=已累计暂停秒数，since=本次暂停起点）
PAUSE_ACC = {"total": 0.0, "since": None, "t0": None}
SESSION = {"started": False, "begin": None}   # 手动开始录音用
BEGIN_LOCK = threading.Lock()
SAVE = {"flag": True}                    # 保存录音与实时转写稿
LLM_ON = {"flag": False}                 # AI 助教运行开关（有 key 时才可开）
LLM_HOLDER = {"llm": None}               # {"key","base","model"}
SESSION_TS = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
SESSION_ID = uuid.uuid4().hex
PERSIST_LOCK = threading.Lock()
FINISH_LOCK = threading.Lock()
REPORT_LOCK = threading.Lock()
ASR_DONE = threading.Event()
ASR_THREAD = None
REFINEMENT_QUEUE = None
JOBS = {}
JOBS_LOCK = threading.Lock()
# 报告段级断点续传缓存：目标（'report' 或 'report:'+归档名）-> {块索引: (指纹, 结果)}。
# 同一目标并发生成已被运行中 job 复用串行化；失败重试沿用缓存，成功后清空。
# 单键 get/set 在 GIL 下原子，工作线程各写各的索引键，无需额外锁。
_REPORT_PIECE_CACHE = {}
# 失败未重试的目标会保留缓存常驻内存，键数超过上限时按插入序淘汰最旧键。
_REPORT_PIECE_CACHE_MAX_KEYS = 8


def _report_piece_cache(target):
    """取目标的段级续传缓存；键数超上限时淘汰最旧键。

    淘汰只损失缓存优化：正在运行的目标若被淘汰，reporting.generate 会
    重建空缓存并重算已完成段，结果正确性不受影响。
    """
    cache = _REPORT_PIECE_CACHE.get(target)
    if cache is None:
        while len(_REPORT_PIECE_CACHE) >= _REPORT_PIECE_CACHE_MAX_KEYS:
            _REPORT_PIECE_CACHE.pop(next(iter(_REPORT_PIECE_CACHE)))
        cache = _REPORT_PIECE_CACHE[target] = {}
    return cache


def data_root():
    return DATA_DIR if DATA_DIR is not None else BASE


class WavRecorder:
    """把 16k 单声道音频流增量写进 wav（toggle 时随时启停，关窗收尾）。"""

    def __init__(self):
        self.lock = threading.Lock()
        self.wf = None
        self.path = None
        self.part = 0
        self.samples_seen = 0
        self.segments = []

    def start(self):
        with self.lock:
            if self.wf:
                return self.path
            REC_DIR.mkdir(exist_ok=True)
            self.part += 1
            self.path = REC_DIR / ("lecture-%s-part%03d.wav" % (SESSION_TS, self.part))
            while self.path.exists():
                self.part += 1
                self.path = REC_DIR / ("lecture-%s-part%03d.wav" % (SESSION_TS, self.part))
            self.wf = wave.open(str(self.path), "wb")
            self.wf.setnchannels(1)
            self.wf.setsampwidth(2)
            self.wf.setframerate(16000)
            self.segments.append({'file': self.path.name, 'start_frame': self.samples_seen, 'frames': 0})
            return self.path

    def write(self, samples):
        with self.lock:
            self.samples_seen += len(samples)
            if not self.wf:
                return
            import numpy as np
            pcm = (np.clip(samples, -1, 1) * 32767).astype(np.int16)
            self.wf.writeframes(pcm.tobytes())
            self.segments[-1]["frames"] += len(samples)

    def spans(self, first, last):
        with self.lock:
            result = []
            for part in self.segments:
                start = max(first, part['start_frame'])
                end = min(last, part['start_frame']+part['frames'])
                if end > start:
                    result.append({'file': part['file'], 'start': (start-part['start_frame'])/16000,
                                   'end': (end-part['start_frame'])/16000, 'approximate': False})
            return result

    def stop(self):
        with self.lock:
            if self.wf:
                try:
                    self.wf.close()
                except Exception:
                    pass
                self.wf = None


RECORDER = WavRecorder()


def transcript_path():
    REC_DIR.mkdir(exist_ok=True)
    return REC_DIR / ("transcript-%s.md" % SESSION_TS)


# ---------------------------------------------------------------- 全局状态
class Store:
    def __init__(self):
        self.lock = threading.Lock()
        self.d = {"status": "idle", "engine": "", "source": "", "llm": "off",
                 "started": False, "started_at": "", "elapsed": "", "partial": "",
                 "lines": [], "cards": [], "note": "", "summary": "",
                 "in_rms": 0.0, "in_peak": 0.0,
                 "save_on": True, "llm_on": False, "save_file": "",
                 "session_id": SESSION_ID, "session_ts": SESSION_TS,
                 "reviews": [], "notes": [], "removed_lines": [], "revision": 0, "ai_status": "未开启",
                 "report": reporting.empty_report(), "report_history": [],
                 "summary_status": "idle", "summary_error": "", "note_file": ""}

    def update(self, **kw):
        with self.lock:
            self.d.update(kw)

    def snapshot(self):
        with self.lock:
            return json.loads(json.dumps(self.d, ensure_ascii=False))


    def delta(self, session_id=None, after_line=0, revision=-1, limit=200):
        with self.lock:
            d = self.d
            horizon = max([0] + [l['id'] for l in d['lines']] + [x['id'] for x in d.get('removed_lines', [])])
            reset = session_id != d['session_id'] or after_line > horizon or revision > d['revision']
            if reset:
                after_line, revision = 0, -1
            candidates = [l for l in d['lines'] if l['id'] > after_line]
            page = candidates[:limit]
            cursor = page[-1]['id'] if page else max(after_line, horizon)
            state = {k: v for k, v in d.items() if k not in ('lines', 'cards', 'reviews', 'notes', 'removed_lines', 'report', 'report_history')}
            state.update(line_count=len(d['lines']), card_count=len(d['cards']), review_count=len(d['reviews']))
            changed = revision != d['revision']
            return copy.deepcopy({'session_id': d['session_id'], 'reset': reset,
                'state': state, 'lines': page,
                'updated_lines': [l for l in d['lines'] if l['id'] <= after_line and l.get('line_revision', 0) > revision],
                'removed_lines': [x['id'] for x in d.get('removed_lines', []) if x['revision'] > revision] if changed else None,
                'notes': d.get('notes', []) if changed else None,
                'next_line': cursor, 'has_more': len(candidates) > limit, 'revision': d['revision'],
                'cards': d['cards'] if changed else None,
                'report': d['report'] if changed else None,
                'reviews': d['reviews'] if changed else None})


STATE = Store()
CARD_SEQ = [0]


def fmt_elapsed():
    now = time.time()
    if PAUSE_ACC["t0"] != T0:          # 新课堂：重置暂停累计
        PAUSE_ACC.update(total=0.0, since=None, t0=T0)
    paused = PAUSE_ACC["total"]
    if PAUSE_ACC["since"] is not None:
        paused += now - PAUSE_ACC["since"]
    s = max(0, int(now - T0 - paused))
    return "%02d:%02d" % (s // 60, s % 60)


# ---------------------------------------------------------------- 术语词典
GLOSSARY = []
_BOX = None


def load_glossary():
    p = BASE / "glossary.json"
    if not p.exists():
        return []
    data = json.loads(p.read_text(encoding="utf-8"))
    items = data["concepts"] if isinstance(data, dict) else data
    for it in items:
        it.setdefault("en", [])
        it.setdefault("cat", "基础")
    items.sort(key=lambda x: len(x["zh"]), reverse=True)  # 长术语优先匹配
    return items


_EN_RE = {}


def _key_hit(key, joined, nospace):
    """joined＝去空格连字符的小写串（应对 ASR 把缩写拆成“G R P O”）；
    nospace＝只去空格的原文（应对“根号 d”这类中英间插空格）。"""
    k = key.lower().strip()
    if not k:
        return False
    if re.search(r"[a-z0-9]", k):
        kj = re.sub(r"[\s\-–]+", "", k)
        if kj not in _EN_RE:
            _EN_RE[kj] = re.compile(r"(?<![a-z0-9])" + re.escape(kj) + r"(?![a-z0-9])")
        return _EN_RE[kj].search(joined) is not None
    return re.sub(r"\s+", "", k) in nospace


class CardBox:
    """同一概念两次出卡片之间的冷却，避免刷屏。"""

    def __init__(self, cooldown):
        self.cooldown = cooldown
        self.last = {}

    def admit(self, term):
        key = re.sub(r"\s+", "", term.lower())
        now = time.time()
        if now - self.last.get(key, -10 ** 9) < self.cooldown:
            return False
        self.last[key] = now
        return True


def atomic_write_text(path, text):
    """temp 写入 + rename 原子替换；写盘失败时清理 .tmp，不留半截文件。"""
    temp = path.with_suffix('.tmp')
    try:
        temp.write_text(text, encoding='utf-8')
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def persist_session(strict=False):
    try:
        with PERSIST_LOCK:
            snap = STATE.snapshot()
            if snap["status"] not in ("stopped", "error"):
                snap["elapsed"] = fmt_elapsed()
            folder = data_root() / "sessions"
            folder.mkdir(exist_ok=True)
            atomic_write_text(folder / (SESSION_TS + ".json"), json.dumps(snap, ensure_ascii=False))
    except OSError:
        STATE.update(note="学习记录保存失败，请检查磁盘空间与目录权限。")
        if strict:
            raise


def persist_transcript(strict=False):
    if not SAVE['flag']:
        return
    try:
        with PERSIST_LOCK:
            snap = STATE.snapshot()
            body = ["# 课堂转写稿 · %s\n" % datetime.now().strftime("%Y-%m-%d %H:%M")]
            body += ["**[%s]** %s\n" % (line['t'], line['text']) for line in snap['lines']]
            atomic_write_text(transcript_path(), "\n".join(body))
    except OSError:
        if strict: raise


def add_card(term, cat, ex, why, src, context="", line_id=None):
    if not term:
        return
    term_key = re.sub(r"[\s-]+", "", term.lower())
    with STATE.lock:
        existing = next((c for c in STATE.d["cards"]
                         if re.sub(r"[\s-]+", "", c["term"].lower()) == term_key), None)
        lines = STATE.d["lines"]
        line = next((l for l in lines if l["id"] == line_id), lines[-1] if lines else None)
        ref = {"line_id": line["id"], "t": line["t"]} if line else None
        if existing:
            if ref and ref not in existing["occurrences"]:
                existing["occurrences"].append(ref)
            # Retain the dictionary explanation while adding a contextual AI explanation.
            if src == "llm":
                existing["detail"] = ex
                existing["why"] = why
            STATE.d["revision"] += 1
        else:
            CARD_SEQ[0] += 1
            STATE.d["cards"].insert(0, {
                "id": CARD_SEQ[0], "term": term, "cat": cat or "", "ex": ex or "",
                "why": why or "", "src": src, "t": line["t"] if line else fmt_elapsed(),
                "created_at": fmt_elapsed(), "line_id": line["id"] if line else None,
                "occurrences": [ref] if ref else [], "context": (context or "")[:500]})
            STATE.d["revision"] += 1
    persist_session()


def next_line_id():
    return 1 + max([0] + [l['id'] for l in STATE.d['lines']] + [x['id'] for x in STATE.d.get('removed_lines', [])])


def can_refine(line_id):
    with STATE.lock:
        line = next((l for l in STATE.d['lines'] if l['id'] == line_id), None)
        return bool(line is not None and not line.get('locked') and not line.get('edited_at'))


def commit_text(text, line_id=None, provisional=False, audio=None):
    text = (text or "").strip()
    if not text:
        return
    with STATE.lock:
        if line_id is None:
            line_id = next_line_id()
            line = {"id": line_id, "t": fmt_elapsed(), "text": text, "audio": audio or []}
            STATE.d["lines"].append(line)
        else:
            line = next((l for l in STATE.d["lines"] if l['id'] == line_id), None)
            if line is None:
                return None
            if line.get('locked') or line.get('edited_at'):
                return line_id
            if line.get('provisional'):
                line['first_pass_text'] = line['text']
            line['text'] = text
        STATE.d['revision'] += 1
        line.update(line_revision=STATE.d['revision'], provisional=provisional)
        for review in STATE.d['reviews']:
            if review['line_id'] == line_id and (review.get('pending_line') or not provisional):
                review['pending_line'] = False
                review['context'] = text
                review['background'] = '\n'.join([l['text'] for l in STATE.d['lines'] if l['id'] <= line_id][-3:])
                STATE.d['revision'] += 1
    persist_transcript()
    if provisional:
        persist_session()
        return line_id
    push_pending(text, line_id)
    # 跨句窗口：老师停顿可能把一个术语切成两句（如「…防奖励」+「作弊」），
    # 实现方式是就地扫描行列表取上一行（id 更小的最近一行）的末尾 50 字，
    # 拼上本句再做词典匹配；冷却机制保证不会因此重复出卡
    with STATE.lock:
        previous = next((l["text"][-50:] for l in reversed(STATE.d["lines"]) if l["id"] < line_id), "")
    window = (previous + " " + text).strip()
    joined = re.sub(r"[\s\-–]+", "", window.lower())
    # 折叠英文小写串内的相邻重复块（如 grpo grpo → grpo），否则词边界匹配会失败
    joined = re.sub(r"[a-z0-9]{4,}",
                    lambda m: re.sub(r"^(.+?)\1+$", r"\1", m.group(0)), joined)
    nospace = re.sub(r"\s+", "", window)
    matched_keys = []
    for g in GLOSSARY:
        for key in [g["zh"]] + g["en"]:
            if _key_hit(key, joined, nospace):
                # A previous-line-only hit is not a fresh source occurrence.
                if (_key_hit(key, re.sub(r"[\s\-–]+", "", previous.lower()), re.sub(r"\s+", "", previous))
                        and not _key_hit(key, re.sub(r"[\s\-–]+", "", text.lower()), re.sub(r"\s+", "", text))):
                    continue
                if any(key in mk for mk in matched_keys):  # 已被更长术语覆盖
                    break
                matched_keys.append(key)
                add_card(g["zh"], g["cat"], g["ex"], "", "glossary", text, line_id)
                break


    persist_session()
    return line_id


# ---------------------------------------------------------------- LLM 助教（可选）
PENDING = {"parts": [], "chars": 0}
PENDING_LOCK = threading.Lock()


def push_pending(t, line_id):
    with PENDING_LOCK:
        PENDING["parts"].append({"id": line_id, "text": t})
        PENDING["chars"] += len(t)


def pending_chars():
    with PENDING_LOCK:
        return PENDING["chars"]


def drain_pending():
    with PENDING_LOCK:
        parts = PENDING["parts"]
        PENDING["parts"], PENDING["chars"] = [], 0
        return parts


SYS_PROMPT = (
    "你是高级机器学习课堂助教，听众是非计算机专业研究生。转写可能有误听。"
    "从片段挑最多2个当前最需要解释的概念，围绕老师正在讨论的问题，"
    "给一句直觉和一个简短例子（explanation，150字内）、why（与当前讲解的关系，60字内）。"
    "必要时解释公式符号，不编造课件或来源；不确定的识别明确注明待核实。"
    "line_id必须是该概念实际出现的输入行编号。没有新难点则返回空数组。"
    '只输出JSON：{"concepts":[{"term":"标准名称","explanation":"...","why":"...","line_id":1}]}'
)


def llm_post(llm, messages, temperature=0.3, extra=None):
    return learning.post(llm, messages, temperature, extra=extra)


def llm_concepts(llm, window):
    text = "\n".join('[%s] %s' % (p['id'], p['text']) for p in window)
    out = llm_post(llm, [{"role": "system", "content": SYS_PROMPT}, {"role": "user", "content": text}])
    m = re.search(r"\{.*\}", out, re.S)
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
        return [c for c in data.get("concepts", []) if isinstance(c, dict) and c.get("term")][:2]
    except (ValueError, AttributeError, TypeError):
        return []


def explainer_loop(cfg):
    # 冷却与触发阈值都可配置：主力模型换成 DeepSeek 后单次只要 4–6 秒，
    # 原来硬编码 25 秒冷却成了主要延迟来源。
    min_chars = int(cfg.get("min_new_chars_for_llm", 300))
    min_gap = float(cfg.get("llm_min_interval_sec", 10))
    idle_gap = float(cfg.get("llm_idle_interval_sec", 30))
    last_call = time.time()
    window = []
    while not STOP["flag"]:
        time.sleep(2)
        llm = LLM_HOLDER["llm"]
        if not LLM_ON["flag"] or not llm:
            drain_pending()
            window = []
            continue
        now = time.time()
        if now - last_call < min_gap or (pending_chars() < min_chars and now - last_call < idle_gap):
            continue
        new = drain_pending()
        if not new:
            continue
        window = (window + new)[-20:]
        while sum(len(p['text']) for p in window) > 3500 and len(window) > 1:
            window.pop(0)
        last_call = now
        STATE.update(ai_status="正在理解当前讲解")
        try:
            cards = llm_concepts(llm, window)
            if STOP['flag'] or not LLM_ON['flag'] or llm != LLM_HOLDER['llm']:
                continue
            STATE.update(ai_status="已更新课堂解释", llm=llm["model"])
            for c in cards:
                line = next((p for p in window if str(p['id']) == str(c.get('line_id'))), None)
                if not line:  # Never fabricate a source timestamp for ungrounded output.
                    continue
                add_card(str(c['term']).strip(), "AI 补充", str(c.get('explanation', '')),
                         str(c.get('why', '')), "llm", line['text'], line['id'])
        except Exception as e:
            STATE.update(ai_status=str(e))


def llm_summary(llm):
    snap = STATE.snapshot()
    return learning.summarize(llm, snap['lines'], snap['reviews'], call=llm_post)


def pick_llm(cfg, no_llm_flag):
    return learning.select_llm(cfg, no_llm_flag)


# ---------------------------------------------------------------- 音频源

def _resample_to_16k(a, sr):
    if sr == 16000 or sr % 16000 != 0:
        return a
    k = sr // 16000
    n = len(a) // k * k
    return a[:n].reshape(-1, k).mean(axis=1)


def gen_file(path):
    import numpy as np
    with wave.open(str(path), "rb") as w:
        if w.getsampwidth() != 2:
            sys.exit("请提供 16bit PCM wav 文件（可用 afconvert 转换）")
        sr, ch = w.getframerate(), w.getnchannels()
        while True:
            raw = w.readframes(1600)
            if not raw:
                break
            a = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
            if ch > 1:
                a = a.reshape(-1, ch).mean(axis=1)
            yield _resample_to_16k(a, sr).astype(np.float32)


def gen_sounddevice(device=None):
    import queue as qmod
    import numpy as np
    import sounddevice as sd
    q = qmod.Queue()

    def cb(indata, frames, t, status):
        q.put(indata[:, 0].copy())

    kw = dict(samplerate=16000, channels=1, dtype="float32",
              blocksize=1600, callback=cb)
    if device is not None:
        kw["device"] = device
    sr = 16000
    try:
        stream = sd.InputStream(**kw)
        stream.start()
    except Exception as e:
        STATE.update(note="16kHz 采集失败（%s），改用 48kHz＋软件重采样" % str(e)[:60])
        kw.update(samplerate=48000, blocksize=4800)
        stream = sd.InputStream(**kw)
        stream.start()
        sr = 48000
    try:
        ema = 0.0
        while True:
            try:
                a = q.get(timeout=0.5)
            except qmod.Empty:
                if STOP['flag']:
                    break
                continue
            a = _resample_to_16k(a, sr).astype(np.float32)
            # 采集诊断：输入电平滚动值（持续≈0 说明进来的就是静音，问题在权限/硬件侧）
            r = float(np.sqrt((a ** 2).mean()))
            ema = 0.85 * ema + 0.15 * r
            STATE.update(in_rms=round(ema, 6),
                         in_peak=round(float(np.abs(a).max()), 4))
            yield a
    finally:
        try:
            stream.stop()
            stream.close()
        except Exception:
            pass


def gen_ffmpeg(device):
    import numpy as np
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "avfoundation",
           "-i", ":%s" % device, "-ar", "16000", "-ac", "1", "-f", "f32le", "-"]
    import selectors
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, bufsize=0)
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(p.stdout, selectors.EVENT_READ)
            pending = b''
            while not STOP['flag']:
                if not selector.select(timeout=0.5):
                    continue
                raw = os.read(p.stdout.fileno(), 6400)
                if not raw:
                    break
                pending += raw
                size = len(pending) // 4 * 4
                if size:
                    yield np.frombuffer(pending[:size], dtype=np.float32)
                    pending = pending[size:]
    finally:
        p.stdout.close()
        if p.poll() is None:
            p.terminate()
            try:
                p.wait(timeout=3)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()


# ---------------------------------------------------------------- 识别
def _pick(d, prefix):
    cand = sorted(glob.glob(str(Path(d) / "*.onnx")))
    cand = [c for c in cand if Path(c).name.startswith(prefix)]
    plain = [c for c in cand if "int8" not in Path(c).name]
    return (plain or cand or [None])[0]


def make_recognizer(model_dir, threads, cfg=None):
    cfg = cfg or {}
    import sherpa_onnx
    tokens = sorted(glob.glob(str(model_dir / "tokens.txt")))
    if not tokens:
        sys.exit("模型目录 %s 里找不到 tokens.txt，请先运行：bash setup.sh" % model_dir)
    enc, dec, jnt = (_pick(model_dir, "encoder"), _pick(model_dir, "decoder"),
                     _pick(model_dir, "joiner"))
    is_transducer = bool(enc and dec and jnt)

    hot = {}
    hw_file = BASE / "hotwords.txt"
    if hw_file.exists():
        hot = {"hotwords_file": str(hw_file),
               "hotwords_score": float(cfg.get("hotwords_score", 1.5)),
               "decoding_method": "modified_beam_search"}

    def _build(with_hot, with_endpoint):
        kw = dict(num_threads=threads, sample_rate=16000, feature_dim=80,
                  provider="cpu")
        if with_endpoint:
            kw.update(enable_endpoint_detection=True,
                      rule1_min_trailing_silence=2.4,
                      rule2_min_trailing_silence=1.5,
                      rule3_min_utterance_length=25)
        if with_hot:
            kw.update(hot)
        if is_transducer:
            return sherpa_onnx.OnlineRecognizer.from_transducer(
                tokens=tokens[0], encoder=enc, decoder=dec, joiner=jnt, **kw)
        m = _pick(model_dir, "model")
        if m:
            return sherpa_onnx.OnlineRecognizer.from_paraformer(
                tokens=tokens[0], model=m, **kw)
        sys.exit("模型目录 %s 里没有可用的 onnx 文件" % model_dir)

    label = "zipformer 中英流式（本地%s）" if is_transducer else "paraformer 中英流式（本地%s）"
    last_err = None
    for with_hot, with_endpoint in ((True, True), (False, True), (False, False)):
        if with_hot and not hot:
            continue
        try:
            rec = _build(with_hot, with_endpoint)
            return rec, label % ("＋热词" if (with_hot and hot) else "")
        except Exception as e:  # 热词或断点参数不被当前版本支持时逐级降级
            last_err = e
            continue
    sys.exit("识别器初始化失败：%s" % last_err)


class StreamASR:
    def __init__(self, rec):
        self.rec = rec
        self.stream = rec.create_stream()
        self.has_endpoint = hasattr(rec, "is_endpoint")

    def feed(self, samples):
        try:
            self.stream.accept_waveform(16000, samples)
        except Exception:
            try:
                self.rec.accept_waveform(self.stream, samples)
            except Exception:
                pass
        self._drain()

    def _drain(self):
        while True:
            try:
                if not self.rec.is_ready(self.stream):
                    break
                self.rec.decode_stream(self.stream)
            except AttributeError:
                try:
                    self.rec.decode(self.stream)
                except Exception:
                    break
            except Exception:
                break

    def partial(self):
        try:
            return self.rec.get_result(self.stream) or ""
        except Exception:
            try:
                return getattr(self.stream.result, "text", "") or ""
            except Exception:
                return ""

    def endpoint(self):
        if not self.has_endpoint:
            return False
        try:
            return self.rec.is_endpoint(self.stream)
        except Exception:
            return False

    def reset(self):
        try:
            self.rec.reset(self.stream)
        except Exception:
            try:
                self.stream = self.rec.create_stream()
            except Exception:
                pass

    def finish(self):
        # zipformer 编码器有右上下文窗口，末尾补 2 秒静音把最后的帧「冲」出来
        try:
            import numpy as np
            self.stream.accept_waveform(16000, np.zeros(32000, dtype=np.float32))
        except Exception:
            pass
        try:
            self.stream.input_finished()
        except Exception:
            try:
                self.rec.input_finished(self.stream)
            except Exception:
                pass
        self._drain()


def run_asr(source, model_dir, threads, cfg=None, throttle=False):
    """断句策略：到自然停顿时，不足 min_commit_chars 的短句不急于成行，
    与后文合并；单段超过 max_seg_sec 强制成行并重建识别流（防止解码状态
    长期累积导致精度漂移，也保证屏幕上每隔一段时间就有新内容）。"""
    cfg = cfg or {}
    if cfg.get('asr_mode', 'streaming') == 'two_pass':
        from asr_two_pass import TwoPassASR, parse_vad_params
        # 配置非法直接抛错交给调用方置 error 状态；不落入下面的回退分支悄悄换引擎。
        parse_vad_params(cfg)
        try:
            runner = TwoPassASR(cfg, threads)
        except Exception as exc:
            STATE.update(note='增强识别暂不可用，已使用标准识别：' + str(exc)[:100])
        else:
            return runner.run(source, sys.modules[__name__], throttle)
    rec, engine = make_recognizer(model_dir, threads, cfg)
    STATE.update(engine=engine, status="running")
    s = StreamASR(rec)
    min_chars = int(cfg.get("min_commit_chars", 20))
    max_seg = float(cfg.get("max_seg_sec", 28))
    seg_start = time.time()
    segment_audio_start = RECORDER.samples_seen
    was_paused = False
    same_rounds = 0
    last_partial = ""

    def flush():
        nonlocal seg_start, same_rounds, last_partial, segment_audio_start
        commit_text(s.partial(), audio=RECORDER.spans(segment_audio_start, RECORDER.samples_seen))
        segment_audio_start = RECORDER.samples_seen
        s.reset()                      # 重建识别流：解码状态归零
        seg_start = time.time()
        same_rounds, last_partial = 0, ""

    for chunk in source:
        if STOP["flag"]:
            break
        if PAUSE["flag"]:
            if not was_paused:
                was_paused = True
                flush()                # 暂停前把已说的话收进逐字稿
                STATE.update(status="paused", partial="")
            time.sleep(0.15)
            continue                   # 暂停期间的音频直接丢弃
        if was_paused:
            was_paused = False
            flush()
            STATE.update(status="running")
        RECORDER.write(chunk)
        s.feed(chunk)
        if throttle:
            time.sleep(0.09)           # 测试/演示：按接近真实速度回放
        p = s.partial()
        STATE.update(partial=p)
        dur = time.time() - seg_start
        # 无 endpoint API 时的静音兜底：结果约 1.8 秒无变化视为停顿
        if p and p == last_partial:
            same_rounds += 1
        else:
            same_rounds, last_partial = 0, p
        silentish = (not s.has_endpoint) and same_rounds >= 18
        if s.endpoint() or silentish:
            if not p or len(p) >= min_chars or dur >= max_seg:
                flush()
                STATE.update(partial="")
        elif dur >= max_seg:           # 一直不停顿也要按段落切
            flush()
            STATE.update(partial="")
    s.finish()
    commit_text(s.partial(), audio=RECORDER.spans(segment_audio_start, RECORDER.samples_seen))
    if hasattr(source, "close"):
        source.close()
    STATE.update(status="stopped", partial="", elapsed=fmt_elapsed())


# ---------------------------------------------------------------- 网页与笔记
def build_notes_markdown(summary="", snap=None):
    snap = snap or STATE.snapshot()
    out = ['# 课堂笔记 · ' + snap.get('started_at', ''), '', '## 本讲主线',
           summary or snap.get('summary') or '尚未生成 AI 总结。', '', '## 个人疑问与复习清单']
    for r in snap.get('reviews', []):
        out.append('- [%s] **[%s] %s**' % ('x' if r.get('done') else ' ', r['t'], r['title']))
        if r.get('context'):
            out.append('  原文：' + r['context'])
        for m in r.get('messages', []):
            out.append('\n%s：%s\n' % ('提问' if m['role'] == 'user' else '助教', m['content']))
    out += ['', '## 概念速查']
    for c in reversed(snap['cards']):
        out += ['### ' + c['term'], c['ex']]
        if c.get('detail'):
            out.append(c['detail'])
        if c.get('why'):
            out.append('课堂关联：' + c['why'])
        out.append('出现位置：' + '、'.join(x['t'] for x in c.get('occurrences', [{'t': c['t']}])))
    out += ['', '## 课堂转写（可能存在误听，请结合录音核对）']
    for line in snap['lines']:
        out.append('**[%s]** %s' % (line['t'], line['text']))
        for note in snap.get('notes', []):
            if note.get('line_id') == line['id']:
                out.append('  > 笔记：' + note['text'].replace('\n', '\n  > '))
    independent = [n for n in snap.get('notes', []) if n.get('line_id') is None]
    if independent:
        out += ['', '## 整节课笔记']
        out += ['> 笔记：' + n['text'].replace('\n', '\n> ') for n in independent]
    return '\n\n'.join(out)


def save_notes():
    with PERSIST_LOCK:
        NOTES_DIR.mkdir(exist_ok=True)
        path = NOTES_DIR / ('notes-%s.md' % SESSION_TS)
        atomic_write_text(path, build_notes_markdown())
        STATE.update(note_file=str(path))
    persist_session(strict=True)
    return str(path)


def add_review(body):
    with STATE.lock:
        snap = STATE.d
        card = next((c for c in snap['cards'] if c['id'] == body.get('card_id')), None)
        line_id = body.get('line_id') or (card or {}).get('line_id')
        line = next((l for l in snap['lines'] if l['id'] == line_id), None)
        if not line and not card:
            line = snap['lines'][-1] if snap['lines'] else None
        pending = bool(not body.get('line_id') and not card and snap.get('partial'))
        title = str(body.get('title') or (card or {}).get('term') or '这里还没懂')[:300]
        # Repeated taps select the existing review, retaining its conversation.
        existing = next((r for r in snap['reviews'] if r['line_id'] == (next_line_id() if pending else (line or {}).get('id'))
                         and r['title'] == title), None)
        if existing:
            return dict(existing)
        context = snap['partial'] if pending else (line or {}).get('text', '')
        before = [l['text'] for l in snap['lines'] if line and l['id'] <= line['id']][-3:]
        r = {'id': uuid.uuid4().hex, 'title': title,
             't': fmt_elapsed() if pending else (line or {}).get('t', fmt_elapsed()),
             'line_id': next_line_id() if pending else (line or {}).get('id'),
             'pending_line': pending,
             'context': context, 'background': '\n'.join(before),
             'explanation': (card or {}).get('ex', ''), 'messages': [], 'done': False}
        snap['reviews'].append(r)
        snap['revision'] += 1
    persist_session()
    if STOP['flag']:
        save_notes()
    return r


def start_job(kind, fn, key=None, job_box=None):
    with JOBS_LOCK:
        for job_id, job in JOBS.items():
            if job['status'] == 'running' and job.get('key') == (key or kind):
                return job_id
        job_id = uuid.uuid4().hex
        # Keep finished task history bounded.
        for old_id in list(JOBS):
            if len(JOBS) <= 80:
                break
            if JOBS[old_id]['status'] != 'running':
                del JOBS[old_id]
        JOBS[job_id] = {'kind': kind, 'key': key or kind, 'status': 'running'}
        # job_box 在线程启动前补 id：工作线程里的进度回调必然能定位到本任务，
        # 消除“回调先于赋值”的受理竞态（否则首段 (0,total) 可能被丢弃）。
        if job_box is not None:
            job_box['id'] = job_id
    def run():
        try:
            result = fn()
            with JOBS_LOCK:
                JOBS[job_id].update(status='done', result=result)
        except Exception as exc:
            with JOBS_LOCK:
                JOBS[job_id].update(status='error', error=str(exc)[:250])
    threading.Thread(target=run, daemon=True).start()
    return job_id


def ask_review(body):
    llm = LLM_HOLDER['llm']
    if not llm:
        raise ValueError('请先在设置中配置 AI 助教。')
    question = str(body.get('question', '')).strip()[:2000]
    if not question:
        raise ValueError('请输入问题。')
    with STATE.lock:
        review = next((r for r in STATE.d['reviews'] if r['id'] == body.get('review_id')), None)
        if not review:
            raise ValueError('没有找到这条复习记录。')
        context = json.loads(json.dumps(review))
    def answer():
        messages = [{'role': 'system', 'content':
            '你是高级机器学习学习助教，服务非计算机专业研究生。先直接回应，再用例子或分步解释。'
            '涉及公式要解释每个符号，使用易读的纯文本公式。不要用长篇背景挤占答案。'
            '转写可能误听；明确区分原文、推断和补充知识，不编造课件页码或出处。'
            '本次围绕：' + context['title'] + '\n课堂上下文：' + context['background'] +
            '\n当前原句：' + context['context'] + '\n已有解释：' + context['explanation']}]
        messages += context['messages'][-8:]
        messages.append({'role': 'user', 'content': question})
        response = llm_post(llm, messages)
        with STATE.lock:
            review['messages'] += [{'role': 'user', 'content': question},
                                   {'role': 'assistant', 'content': response}]
            STATE.d['revision'] += 1
        persist_session()
        if STOP['flag']:
            save_notes()
        return {'review_id': review['id']}
    return start_job('ask', answer, key='ask:' + review['id'])


def update_report(report):
    with STATE.lock:
        STATE.d['report'] = report
        STATE.d['revision'] += 1
    persist_session(strict=True)


def report_progress_writer(job_box):
    """reporting.generate 的 on_progress 落点：段级进度写进 JOBS[job_id]['progress']。

    始终持 JOBS_LOCK 写入（native_backend /jobs 读取端是 deepcopy 快照）；
    任务已到 done/error 或 box 未补 id 时静默丢弃，进度只服务 running 展示。
    """
    def on_progress(done, total):
        job_id = job_box.get('id')
        if not job_id:
            return
        with JOBS_LOCK:
            job = JOBS.get(job_id)
            if job is not None and job['status'] == 'running':
                job['progress'] = {'done': done, 'total': total}
    return on_progress


def request_archive_report(name, regenerate=False):
    """Generate from an archive without importing it into the live lesson."""
    if not isinstance(name, str) or not re.fullmatch(r'[0-9-]+', name):
        raise ValueError('无效的课堂记录。')
    path = data_root() / 'sessions' / (name + '.json')
    key = 'report:' + name

    def write_report(report, previous=None):
        # Share the persistence lock with current-session writers. Re-read at
        # completion so only report fields change, preserving other saved edits.
        with PERSIST_LOCK:
            saved = json.loads(path.read_text(encoding='utf-8'))
            saved['report'] = report
            if previous and previous.get('markdown'):
                saved.setdefault('report_history', []).append(
                    dict(copy.deepcopy(previous), status='done', error=''))
            atomic_write_text(path, json.dumps(saved, ensure_ascii=False))

    with REPORT_LOCK:
        # Missing files must fail even when a job for that name is still present.
        with PERSIST_LOCK:
            if not path.is_file():
                raise FileNotFoundError('课堂记录不存在。')
            snap = json.loads(path.read_text(encoding='utf-8'))
        with JOBS_LOCK:
            for jid, job in JOBS.items():
                if job.get('key') == key and job['status'] == 'running':
                    return jid
        old = dict(reporting.empty_report(), **snap.get('report', {}))
        if old['status'] == 'done' and not regenerate:
            return start_job('report', lambda: {'report': old}, key=key)
        if not snap.get('lines'):
            raise ValueError('本节暂无转写，无法生成课后报告。')
        llm = copy.deepcopy(LLM_HOLDER['llm'])
        write_report(dict(old, status='running', error=''))
        job_box = {}

        def generate():
            try:
                if not llm:
                    raise ValueError('请先在设置中配置 AI 助教，然后重试生成报告。')
                markdown = reporting.generate(llm, snap, call=llm_post,
                                               cache=_report_piece_cache(key),
                                               on_progress=report_progress_writer(job_box))
                _REPORT_PIECE_CACHE.pop(key, None)
                report = dict(markdown=markdown, status='done',
                    generated_at=datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                    model=llm.get('model', ''), error='')
                write_report(report, previous=old)
                return {'report': report}
            except Exception as exc:
                write_report(dict(old, status='error', error=str(exc)[:250]))
                raise
        return start_job('report', generate, key=key, job_box=job_box)


def request_report(regenerate=False, file=None):
    if file is not None:
        return request_archive_report(file, regenerate)
    # Acceptance is serialized, including the transition to running and job creation.
    with REPORT_LOCK:
        snap = STATE.snapshot()
        old = snap['report']
        with JOBS_LOCK:
            for jid, job in JOBS.items():
                if job.get('key') == 'report' and job['status'] == 'running':
                    return jid
        if old['status'] == 'done' and not regenerate:
            return start_job('report', lambda: {'report': old})
        if not snap['lines']:
            raise ValueError('本节暂无转写，无法生成课后报告。')
        llm = copy.deepcopy(LLM_HOLDER['llm'])
        update_report(dict(old, status='running', error=''))
        job_box = {}
        def generate():
            try:
                if not llm:
                    raise ValueError('请先在设置中配置 AI 助教，然后重试生成报告。')
                markdown = reporting.generate(llm, snap, call=llm_post,
                                               cache=_report_piece_cache('report'),
                                               on_progress=report_progress_writer(job_box))
                _REPORT_PIECE_CACHE.pop('report', None)
                report = dict(markdown=markdown, status='done',
                    generated_at=datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                    model=llm.get('model', ''), error='')
                with STATE.lock:
                    if old.get('markdown'):
                        STATE.d['report_history'].append(dict(copy.deepcopy(old), status='done', error=''))
                update_report(report)
                return {'report': report}
            except Exception as exc:
                # Retry failures keep the previous successful Markdown and metadata.
                error = str(exc)[:250]
                update_report(dict(old, status='error', error=error))
                raise
        return start_job('report', generate, job_box=job_box)


def finish_session(asr_timeout=None, summarize=True):
    with BEGIN_LOCK:
        if not SESSION['started']:
            return ''
        STOP['flag'] = True
    with FINISH_LOCK:
        if STATE.snapshot()['summary_status'] == 'done':
            return STATE.snapshot()['note_file']
        STOP['flag'] = True
        STATE.update(status='finishing', summary_status='running', summary_error='')
        # Wait until pending ASR text is flushed before closing audio or summarizing.
        if ASR_THREAD and ASR_THREAD.is_alive():
            if not ASR_DONE.wait(asr_timeout):
                STATE.update(note='语音识别尚未完成收尾，请稍后重试结束课堂。')
                save_notes()
                raise TimeoutError('语音识别尚未完成收尾；当前记录已保存，后端保持运行。')
        RECORDER.stop()
        STATE.update(status='stopped', partial='', elapsed=STATE.snapshot().get('elapsed') or fmt_elapsed())
        save_notes()  # Save the source and questions before any cloud work.
        try:
            if summarize and LLM_ON['flag'] and LLM_HOLDER['llm'] and STATE.snapshot()['lines']:
                STATE.update(summary=llm_summary(LLM_HOLDER['llm']))
            STATE.update(summary_status='done')
        except Exception as exc:
            STATE.update(summary_status='error', summary_error=str(exc))
        path = save_notes()
        if summarize and STATE.snapshot()['lines'] and LLM_HOLDER['llm']:
            def final_report():
                # A manually requested report may still reflect an earlier transcript.
                # Wait for it, then snapshot the fully flushed lesson for the final report.
                while True:
                    with JOBS_LOCK:
                        pending = any(j.get('key') == 'report' and j['status'] == 'running' for j in JOBS.values())
                    if not pending:
                        return request_report(regenerate=True)
                    time.sleep(.05)
            start_job('report-finalize', final_report)
        return path


def session_list():
    rows = []
    rec_dir = data_root() / 'recordings'
    for p in sorted((data_root() / 'sessions').glob('*.json'), reverse=True)[:100]:
        try:
            d = json.loads(p.read_text(encoding='utf-8'))
            row = {'file': p.stem, 'started_at': d.get('started_at', p.stem),
                   'lines': len(d['lines']), 'reviews': len(d.get('reviews', [])),
                   'cards': len(d.get('cards', [])),
                   'report': (d.get('report') or {}).get('status', 'idle'),
                   'session_id': d['session_id']}
            row.update(_recording_usage(rec_dir, p.stem))
            rows.append(row)
        except (OSError, ValueError, KeyError):
            continue
    return rows


def _recording_usage(rec_dir, ts):
    """按会话时间戳前缀统计该课录音文件的数量与字节数（只读 st_size）。"""
    if not re.fullmatch(r'[0-9-]+', ts or ''):
        return {}
    try:
        directory = rec_dir.resolve()
        candidates = [rec_dir / ('lecture-' + ts + '.wav')] + sorted(rec_dir.glob('lecture-' + ts + '-part*.wav'))
        files = [p for p in candidates if p.is_file() and p.resolve().parent == directory]
    except OSError:
        return {'recordings_count': 0, 'recordings_bytes': 0}
    total = 0
    for p in files:
        try:
            total += p.stat().st_size
        except OSError:
            pass
    return {'recordings_count': len(files), 'recordings_bytes': total}


class SessionMissing(ValueError):
    """归档课堂文件缺失；带 code/status 供 native_backend.failure 直接映射为
    404 session_not_found（companion 层不得反向 import native_backend，
    故用属性承载，与 MergeBlocked 同法）。名字非法仍用普通 ValueError。"""

    def __init__(self, message='课堂记录不存在。'):
        super().__init__(message)
        self.code, self.status = 'session_not_found', 404


def load_session(name):
    if not re.fullmatch(r'[0-9-]+', name):
        raise ValueError('无效的课堂记录。')
    p = data_root() / 'sessions' / (name + '.json')
    if not p.is_file():
        raise SessionMissing('课堂记录不存在。')
    from recording_access import enrich
    snap = json.loads(p.read_text(encoding='utf-8'))
    snap.setdefault('session_ts', name)
    return enrich(data_root(), snap, name)


def _t_seconds(value):
    """'MM:SS'（分钟可超 99）→ 秒；非法值返回 None。"""
    try:
        minutes, seconds = str(value).split(':')
        return int(minutes) * 60 + float(seconds)
    except (ValueError, AttributeError):
        return None


def _t_format(seconds):
    seconds = max(0, int(round(seconds)))
    return '%02d:%02d' % (seconds // 60, seconds % 60)


def _session_duration_seconds(snap):
    """该节课的相对时长：优先 elapsed，兜底取最长行时间戳。"""
    candidates = [_t_seconds(snap.get('elapsed'))]
    candidates += [_t_seconds(line.get('t')) for line in snap.get('lines', [])]
    return max([value for value in candidates if value is not None], default=0.0)


class MergeBlocked(ValueError):
    """合并请求被守卫拦截；带 code/status 供 native_backend.failure 通用映射
    （companion 层不得反向 import native_backend，故用属性承载而非 APIError）。"""

    def __init__(self, message, code='merge_blocked', status=409):
        super().__init__(message)
        self.code, self.status = code, status


def merge_sessions(files):
    """把多节历史课堂合并为一个全新会话文件；所有源文件保持原样。

    - 源按 started_at 升序拼接（分钟分辨率下再按文件名决胜，顺序稳定）；
    - lines 全局重编号 1..N，每行带 source（最初来源课堂 stem；嵌套合并时
      保留最内层，指向真实课堂而非中间合并产物），行内 audio span 附
      source_session（同样保留最内层），供录音回放按来源课堂定位原录音；
    - t 时间戳按源会话顺序做累计偏移（后续课堂加上前面课堂的总时长）；
    - cards 按归一化术语去重合并 occurrences 并重编 id 1..M；
      notes/reviews 的 line_id 按映射表重定向，无法映射的置空；
    - 丢弃 removed_lines（陈旧行号，归档链路不消费）；report 置 idle。
    - 正在录制中的当前课堂不得混入合并（其快照会永远落后于实时状态）；
      崩溃遗留的陈旧历史会话不受此限，可照常合并。
    """
    if (not isinstance(files, list) or len(files) < 2 or len(set(files)) != len(files)
            or not all(isinstance(name, str) and re.fullmatch(r'[0-9-]+', name) for name in files)):
        raise ValueError('请提供至少两个互不相同的合法课堂记录。')
    folder = data_root() / 'sessions'
    with PERSIST_LOCK:
        sources = []
        for name in files:
            path = folder / (name + '.json')
            if not path.is_file():
                raise FileNotFoundError('课堂记录不存在。')
            sources.append((name, json.loads(path.read_text(encoding='utf-8'))))
        # 守卫只拦当前进程正在录的这节课：文件 stem 等于本会话 session_ts
        # 且状态尚未收尾（running/paused/starting 等）。其他非 stopped 的历史
        # 文件（崩溃遗留）没有 API 能转 stopped，若一并拦截将永远无法合并。
        snap_now = STATE.snapshot()
        if (snap_now.get('session_ts') or SESSION_TS) in files and snap_now.get('status') not in ('stopped', 'error'):
            raise MergeBlocked('该课堂尚未结束，请先结束后再合并。', code='lesson_not_finished', status=409)
        sources.sort(key=lambda item: (item[1].get('started_at') or item[0], item[0]))

        offsets, id_maps = {}, {}
        running = 0.0
        for name, snap in sources:
            offsets[name] = running
            id_maps[name] = {}
            running += _session_duration_seconds(snap)

        lines, reviews, notes = [], [], []
        next_id = 1
        for name, snap in sources:
            offset = offsets[name]
            id_map = id_maps[name]
            for line in snap.get('lines', []):
                item = copy.deepcopy(line)
                seconds = _t_seconds(item.get('t'))
                if seconds is not None:
                    item['t'] = _t_format(seconds + offset)
                item['id'] = next_id
                # 嵌套合并（合并产物再被合并）时保留最内层来源：中间合并 stem
                # 不是真实课堂，行 source 与 span source_session 应指向最初课堂。
                item['source'] = item.get('source') or name
                for span in item.get('audio', []):
                    span.pop('url', None)
                    span['source_session'] = span.get('source_session') or name
                id_map[line.get('id')] = (next_id, item['t'])
                lines.append(item)
                next_id += 1

        cards, by_term = [], {}
        for name, snap in sources:
            offset = offsets[name]
            id_map = id_maps[name]
            for card in snap.get('cards', []):
                # 与课堂内 add_card 同一归一化键（[\s-]+ 去空白与连字符、小写），
                # 保证跨会话去重口径一致，如 'machine learning' == 'machine-learning'。
                key = re.sub(r"[\s-]+", "", str(card.get('term', '')).lower())
                target = by_term.get(key)
                if target is None:
                    target = copy.deepcopy(card)
                    target['occurrences'] = []
                    cards.append(target)
                    by_term[key] = target
                    anchor = id_map.get(card.get('line_id'))
                    target['line_id'] = anchor[0] if anchor else None
                    stamped = anchor[1] if anchor else _t_format(
                        offset + (_t_seconds(card.get('t')) or 0.0))
                    target['t'] = stamped
                    target['created_at'] = _t_format(
                        offset + (_t_seconds(card.get('created_at')) or 0.0))
                for ref in card.get('occurrences', []):
                    mapped = id_map.get(ref.get('line_id'))
                    if not mapped:
                        continue
                    new_ref = {'line_id': mapped[0], 't': mapped[1]}
                    if new_ref not in target['occurrences']:
                        target['occurrences'].append(new_ref)
        for index, card in enumerate(cards, 1):
            card['id'] = index

        for name, snap in sources:
            offset = offsets[name]
            id_map = id_maps[name]
            for review in snap.get('reviews', []):
                item = copy.deepcopy(review)
                anchor = id_map.get(item.get('line_id'))
                item['line_id'] = anchor[0] if anchor else None
                seconds = _t_seconds(item.get('t'))
                if seconds is not None:
                    item['t'] = _t_format(seconds + offset)
                reviews.append(item)
            for note in snap.get('notes', []):
                item = copy.deepcopy(note)
                anchor = id_map.get(item.get('line_id'))
                item['line_id'] = anchor[0] if anchor else None
                notes.append(item)

        folder.mkdir(exist_ok=True)
        base = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
        stem, attempt = base, 0
        while (folder / (stem + '.json')).exists():
            attempt += 1
            stem = '%s-%d' % (base, attempt)
        merged = {'status': 'stopped', 'engine': '', 'source': 'merge', 'llm': '',
                  'started': True, 'started_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                  'elapsed': _t_format(running), 'partial': '',
                  'lines': lines, 'cards': cards, 'note': '', 'summary': '',
                  'in_rms': 0.0, 'in_peak': 0.0,
                  'save_on': False, 'llm_on': False, 'save_file': '',
                  'session_id': uuid.uuid4().hex, 'session_ts': stem,
                  'reviews': reviews, 'notes': notes, 'removed_lines': [],
                  'revision': 0, 'ai_status': '未开启',
                  'report': reporting.empty_report(), 'report_history': [],
                  'summary_status': 'idle', 'summary_error': '', 'note_file': '',
                  'merged_from': [name for name, _ in sources]}
        path = folder / (stem + '.json')
        # atomic_write_text：写盘失败（如磁盘满）不留 .tmp 残留。
        atomic_write_text(path, json.dumps(merged, ensure_ascii=False))
        return {'file': stem}


# 请求体字节墙：只是滥用防护，不是文本契约——真实上限是单段 30000 字符
# （transcript_tools.MAX_TEXT_CHARS）。按 JSON \uD83D\uDE00 形式的最坏转义
# （非 BMP 代理对每字 12 字节）加 64KB 结构余量推导，保证合法载荷不会被误拒。
_MAX_BODY_BYTES = transcript_tools.MAX_TEXT_CHARS * 12 + 65536


class RequestTooLong(ValueError):
    """请求体超过字节上限；带 code/status 供 native_backend.failure 映射。"""

    def __init__(self, message):
        super().__init__(message)
        self.code, self.status = 'request_too_long', 400


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, body, ctype, code=200, download=False):
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        if download:
            self.send_header('Content-Disposition', 'attachment; filename="lecture-notes.md"')
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def json(self, value, code=200):
        self._send(json.dumps(value, ensure_ascii=False).encode(), 'application/json; charset=utf-8', code)

    def do_GET(self):
        path = urlparse(self.path).path
        query = parse_qs(urlparse(self.path).query)
        try:
            if path in ('/', '/index.html', '/app.css', '/theme-glass.css', '/app.js', '/favicon.png', '/apple-touch-icon.png'):
                file = STATIC / ('index.html' if path == '/' else path[1:])
                types = {'.html': 'text/html; charset=utf-8', '.css': 'text/css; charset=utf-8',
                         '.js': 'text/javascript; charset=utf-8', '.png': 'image/png'}
                self._send(file.read_bytes(), types[file.suffix])
            elif path == '/state':
                snap = STATE.snapshot()
                snap.update(elapsed=('00:00' if snap['status'] == 'idle' else
                                     snap.get('elapsed') if snap['status'] in ('stopped', 'error') else fmt_elapsed()),
                            started=SESSION['started'], paused=PAUSE['flag'], save_on=SAVE['flag'],
                            llm_on=LLM_ON['flag'], llm_ready=bool(LLM_HOLDER['llm']),
                            provider=(LLM_HOLDER['llm'] or {}).get('provider', 'glm'))
                self.json(snap)
            elif path == '/settings':
                with learning.CONFIG_LOCK:
                    self.json(learning.public_config(learning.read_config(data_root())))
            elif path == '/jobs':
                with JOBS_LOCK:
                    job = dict(JOBS.get(query.get('id', [''])[0], {'status': 'error', 'error': '任务已过期，请重试。'}))
                self.json(job)
            elif path == '/sessions':
                self.json(session_list())
            elif path == '/session':
                self.json(load_session(query.get('file', [''])[0]))
            elif path == '/notes.md':
                snap = load_session(query['file'][0]) if query.get('file') else STATE.snapshot()
                self._send(build_notes_markdown(snap=snap).encode(), 'text/markdown; charset=utf-8', download=True)
            else:
                self.json({'error': '页面不存在'}, 404)
        except (OSError, ValueError) as exc:
            self.json({'error': '无法读取所请求的记录。'}, 400)

    def _read_json(self):
        raw = (self.headers.get('Content-Length') or '0').strip()
        try:
            n = int(raw)
        except ValueError:
            raise ValueError('请求头 Content-Length 无效。')
        if n < 0:
            raise ValueError('请求头 Content-Length 无效。')
        if n > _MAX_BODY_BYTES:
            raise RequestTooLong('请求体超过上限 %d 字节。' % _MAX_BODY_BYTES)
        body = json.loads(self.rfile.read(n).decode()) if n else {}
        if not isinstance(body, dict):
            raise ValueError('请求格式不正确。')
        return body

    def do_POST(self):
        origin = self.headers.get('Origin')
        if origin and urlparse(origin).netloc != self.headers.get('Host'):
            self.json({'ok': False, 'error': '请求来源不匹配。'}, 403)
            return
        try:
            self.json(self.action(self.path, self._read_json()))
        except (ValueError, KeyError, TypeError) as exc:
            self.json({'ok': False, 'error': str(exc)[:200]}, 400)
        except Exception:
            traceback.print_exc(file=sys.stderr)
            self.json({'ok': False, 'error': '操作失败，请检查磁盘空间和应用日志。'}, 500)

    def action(self, path, body):
        if path == '/start':
            begin = SESSION.get('begin')
            if begin is None:
                raise ValueError('当前模式不支持手动开始录音。')
            return {'ok': True, 'started': True, 'already': not begin()}
        if path in ('/pause', '/resume', '/save') and STOP['flag']:
            raise ValueError('本节课已结束。重新打开应用可开始新课堂。')
        if path in ('/pause', '/resume'):
            if not SESSION['started']:
                raise ValueError('请先开始上课。')
            PAUSE['flag'] = path == '/pause'
            PAUSE_ACC['t0'] = T0
            if PAUSE['flag']:
                if PAUSE_ACC['since'] is None:
                    PAUSE_ACC['since'] = time.time()
            elif PAUSE_ACC['since'] is not None:
                PAUSE_ACC['total'] += time.time() - PAUSE_ACC['since']
                PAUSE_ACC['since'] = None
            STATE.update(status='paused' if PAUSE['flag'] else 'running')
            return {'ok': True, 'paused': PAUSE['flag']}
        if path == '/save':
            on = bool(body.get('on'))
            if on and SESSION['started']:
                p = RECORDER.start()
                STATE.update(save_file=str(p))
            else:
                RECORDER.stop()
                STATE.update(save_file='')
            SAVE['flag'] = on
            with learning.CONFIG_LOCK:
                cfg = learning.read_config(data_root())
                cfg['save_media'] = on
                learning.save_config(data_root(), cfg)
            STATE.update(save_on=on)
            return {'ok': True}
        if path in ('/settings', '/settings/test'):
            with learning.CONFIG_LOCK:
                cfg = learning.candidate_config(learning.read_config(data_root()), body)
                llm = pick_llm(cfg, False)
                if path == '/settings':
                    cfg['llm_enabled'] = bool(body.get('on', True))
                    learning.save_config(data_root(), cfg)
                    LLM_HOLDER['llm'] = llm
                    LLM_ON['flag'] = bool(llm) and bool(body.get('on', True))
                    STATE.update(llm=(llm or {}).get('model', 'off'),
                                 ai_status='等待课堂内容' if LLM_ON['flag'] else '未开启')
                    return {'ok': True, 'settings': learning.public_config(cfg)}
            if not llm:
                raise ValueError('请填写 API Key。')
            return {'ok': True, 'job_id': start_job('test', lambda: llm_post(llm,
                [{'role': 'user', 'content': '请只回复：连接成功。'}]))}
        if path == '/llm':
            if body.get('on') and not LLM_HOLDER['llm']:
                raise ValueError('请先在设置中填写 API Key。')
            LLM_ON['flag'] = bool(body.get('on'))
            STATE.update(ai_status='等待课堂内容' if LLM_ON['flag'] else '未开启')
            return {'ok': True}
        if path == '/review':
            return {'ok': True, 'review': add_review(body)}
        if path == '/review/update':
            with STATE.lock:
                r = next((r for r in STATE.d['reviews'] if r['id'] == body.get('id')), None)
                if not r:
                    raise ValueError('复习记录不存在。')
                r['done'] = bool(body.get('done'))
                if body.get('title'):
                    r['title'] = str(body['title'])[:300]
                STATE.d['revision'] += 1
            persist_session()
            if STOP['flag']:
                save_notes()
            return {'ok': True}
        if path == '/ask':
            return {'ok': True, 'job_id': ask_review(body)}
        if path in ('/finish', '/shutdown'):
            STOP['flag'] = True
            return {'ok': True, 'job_id': start_job('finish', finish_session)}
        raise ValueError('不支持的操作。')


def lan_ip():
    try:
        s_ = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s_.connect(("8.8.8.8", 80))
        ip = s_.getsockname()[0]
        s_.close()
        return ip
    except Exception:
        return "?"


# ---------------------------------------------------------------- 主流程
def parse_args():
    ap = argparse.ArgumentParser(description="课堂实时转写 + 概念提示")
    ap.add_argument("--source", choices=["mic", "file"], default="mic")
    ap.add_argument("--file", help="wav 文件路径（--source file 时使用）")
    ap.add_argument("--capture", choices=["sounddevice", "ffmpeg"], help="麦克风采集后端")
    ap.add_argument("--device", type=int, help="输入设备序号（0/1，见启动时打印的设备列表）")
    ap.add_argument("--ffmpeg-device", help="avfoundation 音频设备序号（--capture ffmpeg）")
    ap.add_argument("--port", type=int)
    ap.add_argument("--host")
    ap.add_argument("--cooldown", type=int, help="同一概念重复出卡片的最小间隔秒数")
    ap.add_argument("--min-chars", type=int, help="断句成行的最少字符数，不足则与后文合并（默认 20）")
    ap.add_argument("--max-seg", type=float, help="单段最长秒数，超过强制成行并刷新识别状态（默认 28）")
    ap.add_argument("--throttle", action="store_true", help="文件模式按接近真实速度回放（测试/演示用）")
    ap.add_argument("--gui", action="store_true", help="桌面窗口模式（pywebview，.app 启动用）")
    ap.add_argument("--no-llm", action="store_true", help="不调用 LLM，只用本地词典")
    ap.add_argument("--serve", action="store_true", help="文件模式下也启动网页")
    ap.add_argument("--threads", type=int)
    ap.add_argument("--model-dir")
    ap.add_argument("--list-ffmpeg-devices", action="store_true")
    return ap.parse_args()


def find_model_dir(cfg):
    if cfg.get("model_dir"):
        return Path(cfg["model_dir"])
    for p in (sorted(glob.glob(str(BASE / "models" / "*" / "tokens.txt"))) +
              sorted(glob.glob(str(BASE / "models" / "tokens.txt")))):
        return Path(p).parent
    sys.exit("未找到语音识别模型，请先运行：bash setup.sh")


def main():
    global GLOSSARY, _BOX, ASR_THREAD
    args = parse_args()
    if args.list_ffmpeg_devices:
        os.system('ffmpeg -f avfoundation -list_devices true -i ""')
        return
    cfg = {}
    cfgp = BASE / "config.json"
    if cfgp.exists():
        cfg = json.loads(cfgp.read_text(encoding="utf-8"))
    GLOSSARY = load_glossary()
    _BOX = CardBox(args.cooldown or int(cfg.get("cooldown_sec", 600)))
    if args.min_chars:
        cfg["min_commit_chars"] = args.min_chars
    if args.max_seg:
        cfg["max_seg_sec"] = args.max_seg
    SAVE["flag"] = bool(cfg.get("save_media", True))
    LLM_HOLDER["llm"] = pick_llm(cfg, args.no_llm)
    LLM_ON["flag"] = bool(LLM_HOLDER["llm"]) and cfg.get("llm_enabled", True)
    llm = LLM_HOLDER["llm"]
    model_dir = Path(args.model_dir) if args.model_dir else find_model_dir(cfg)
    threads = args.threads or int(cfg.get("threads", 4))
    STATE.update(source=args.source, save_on=SAVE["flag"],
                 llm=(llm or {}).get("model", "off") if LLM_ON["flag"] else "off",
                 started_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

    need_server = args.serve or args.source == "mic" or args.gui
    port = args.port or int(cfg.get("port", 8765))
    host = args.host or cfg.get("host", "0.0.0.0")
    if need_server:
        httpd = ThreadingHTTPServer((host, port), Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
    threading.Thread(target=explainer_loop, args=(cfg,), daemon=True).start()

    print("课本概念词典：%d 条 | 识别模型：%s" % (len(GLOSSARY), model_dir))
    print("AI 助教：%s" % ((llm and llm["model"]) or
                           "关闭（未检测到 GLM_API_KEY / ZHIPUAI_API_KEY / OPENAI_API_KEY）"))
    if need_server:
        print("网页面板：本机 http://127.0.0.1:%d ｜ 同 Wi-Fi 设备 http://%s:%d"
              % (port, lan_ip(), port))
    def make_source():
        """建采集源。麦克风流在第一次取数据时才真正打开。"""
        if args.source == "file":
            if not args.file:
                sys.exit("--source file 需要同时指定 --file xxx.wav")
            print("处理文件：%s" % args.file)
            return gen_file(args.file)
        cap = args.capture or cfg.get("capture", "sounddevice")
        dev = args.ffmpeg_device or cfg.get("ffmpeg_device", "0")
        if cap == "ffmpeg":
            print("麦克风采集：ffmpeg（avfoundation 设备 %s）" % dev)
            return gen_ffmpeg(dev)
        if args.device is None:
            import sounddevice as _sd
            try:
                for i, d in enumerate(_sd.query_devices()):
                    if d["max_input_channels"] > 0:
                        print("  输入设备[%d] %s" % (i, d["name"]))
            except Exception:
                pass
        print("麦克风采集：%s" % cap)
        return gen_sounddevice(args.device)

    def finalize():
        return finish_session()

    def recognize(source):
        try:
            run_asr(source, model_dir, threads, cfg, args.throttle)
        except BaseException as exc:
            STATE.update(status='error', note='语音识别未能运行：' + str(exc)[:160])
        finally:
            ASR_DONE.set()
            persist_session()

    def begin():
        """开始本节课：建采集源 → 开录音 → 起识别线程。已开始过则返回 False。"""
        global T0, ASR_THREAD
        with BEGIN_LOCK:
            if STOP['flag']:
                raise ValueError('本节课已结束，请重新打开应用。')
            if SESSION["started"]:
                return False
            SESSION["started"] = True
        T0 = time.time()
        STATE.update(started=True, status='starting', note='', partial='', elapsed='00:00',
                     started_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        source = make_source()
        if args.source != "file" and SAVE["flag"]:
            print("💾 保存：开 → %s" % RECORDER.start())
        if args.source != "file":
            print("录音中…… 面板上可随时 ⏸ 暂停 / ▶ 继续；Ctrl-C 结束并生成笔记")
        th = threading.Thread(target=recognize, args=(source,), daemon=True)
        with BEGIN_LOCK:
            globals()["ASR_THREAD"] = th
        th.start()
        return True

    # 窗口打开后不采集，等面板上的「开始上课」
    SESSION["begin"] = begin
    if args.source == "file":
        begin()          # 文件模式是批处理，仍然直接开始

    if args.gui:
        try:
            import webview
            try:                    # 从终端直接 --gui 启动时也挂上应用图标
                from AppKit import NSApplication, NSImage
                _icns = BASE / "icons" / "AppIcon.icns"
                if _icns.exists():
                    NSApplication.sharedApplication().setApplicationIconImage_(
                        NSImage.alloc().initWithContentsOfFile_(str(_icns)))
            except Exception:
                pass
            win = webview.create_window("课堂伴侣 · 高级机器学习",
                                        "http://127.0.0.1:%d" % port,
                                        width=1280, height=880)
            webview.start()
        except ImportError:
            import webbrowser
            print("（未安装 pywebview，改用浏览器窗口打开）")
            webbrowser.open("http://127.0.0.1:%d" % port)
            while not STOP["flag"]:
                time.sleep(0.5)
        finally:
            finalize()
        return

    begin()
    try:
        ASR_DONE.wait()
    except KeyboardInterrupt:
        print("\n收到停止信号，正在收尾……")
    finally:
        finalize()


if __name__ == "__main__":
    main()
