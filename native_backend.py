#!/usr/bin/env python3
"""Independent local service for the native macOS UI (no GUI or mic on startup)."""
import argparse
import contextlib
import copy
import json
import mimetypes
import os
from pathlib import Path
import signal
import sys
import tempfile
import threading
import time
import traceback
from collections import OrderedDict
from http.server import ThreadingHTTPServer
import re
from urllib.parse import parse_qs, urlparse, unquote

import companion
import learning
import transcript_tools
import recording_access

API_VERSION = 1
BACKEND_VERSION = '1.0.1'


class LocalHTTPServer(ThreadingHTTPServer):
    request_queue_size = 32
    daemon_threads = True


class APIError(ValueError):
    def __init__(self, code, message, status=400):
        super().__init__(message)
        self.code, self.status = code, status


def options(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--port', type=int, default=0, help='0 asks the OS for a free loopback port')
    ap.add_argument('--data-dir', type=Path, help='Config, notes, recordings and sessions; defaults to project directory')
    ap.add_argument('--model-dir', type=Path)
    ap.add_argument('--source', choices=['mic', 'file'], default='mic')
    ap.add_argument('--file', type=Path)
    ap.add_argument('--capture', choices=['sounddevice', 'ffmpeg'])
    ap.add_argument('--device', type=int)
    ap.add_argument('--ffmpeg-device')
    ap.add_argument('--threads', type=int)
    ap.add_argument('--throttle', action='store_true')
    ap.add_argument('--no-llm', action='store_true')
    ap.add_argument('--demo', action='store_true', help='Deterministic demo; no microphone, model or cloud requests')
    ap.add_argument('--parent-pid', type=int, help='Gracefully shut down when the native parent process disappears')
    ap.add_argument('--asr-stop-timeout', type=float, default=20)
    args = ap.parse_args(argv)
    if not 0 <= args.port <= 65535:
        ap.error('port must be between 0 and 65535')
    if args.asr_stop_timeout <= 0 or (args.threads is not None and args.threads < 1):
        ap.error('threads and asr-stop-timeout must be positive')
    if args.parent_pid is not None and args.parent_pid < 1:
        ap.error('parent-pid must be positive')
    if args.source == 'file' and not args.file and not args.demo:
        ap.error('--source file requires --file')
    return args


DEMO_REPLY = '演示回答：学习率决定每次参数更新的步幅。这是固定示例，不是模型生成结果。'


def demo_llm_reply(llm, messages, *_args, **_kwargs):
    """Deterministic demo stand-in for llm_post; never performs a cloud request.

    Report map prompts (source rows carry "[t] 类型：" prefixes and the system
    prompt asks for JSON only) receive a valid report JSON built from the
    input's own timestamps; the overview reduction receives a fixed sentence;
    every other prompt (ask/explain/smoke paths) keeps the fixed demo answer.
    """
    source, system = '', ''
    for message in reversed(list(messages or [])):
        if not isinstance(message, dict):
            continue
        content = str(message.get('content', ''))
        if message.get('role') == 'system':
            system = system or content
        else:
            source = source or content
    stamps = re.findall(r'^\[([^\]]+)\]', source, re.M)
    if stamps and '仅返回JSON' in system:
        seen = list(dict.fromkeys(stamps))[:5]
        return json.dumps({
            'overview': '（演示）本段为固定演示数据，用于展示报告版式与时间戳跳转。',
            'topics': [{'title': '（演示）主题 ' + t, 't': t,
                        'body': '（演示）这是固定演示讲解，不是模型生成结果。'} for t in seen],
            'terms': [{'term': '（演示）术语', 'definition': '固定演示数据，不是模型生成结果。'}]},
            ensure_ascii=False)
    if '课堂概览' in system:
        return '（演示）本讲概览：这是固定演示内容，覆盖输入材料中出现的主要主题。'
    return DEMO_REPLY


class BackendRuntime:
    """Owns one lesson per process. HTTP remains usable after a lesson finishes."""
    def __init__(self, args, engine=companion):
        self.args, self.c = args, engine
        self.command_lock = threading.RLock()
        self.requests = OrderedDict()
        self.exit_ready = threading.Event()
        self.closing = False
        self.shutdown_error = ''
        self.shutdown_job = None
        self._demo_dir = tempfile.TemporaryDirectory(prefix='lecture-demo-') if args.demo and not args.data_dir else None
        root = args.data_dir or (Path(self._demo_dir.name) if self._demo_dir else engine.BASE)
        root = root.expanduser().resolve()
        root.mkdir(parents=True, exist_ok=True)
        engine.DATA_DIR = root
        engine.NOTES_DIR, engine.REC_DIR = root / 'notes', root / 'recordings'
        self.cfg = {} if args.demo else learning.read_config(root)
        engine.GLOSSARY = engine.load_glossary()
        engine._BOX = engine.CardBox(int(self.cfg.get('cooldown_sec', 600)))
        engine.SAVE['flag'] = False if args.demo else bool(self.cfg.get('save_media', True))
        engine.LLM_HOLDER['llm'] = engine.pick_llm(self.cfg, args.no_llm)
        engine.LLM_ON['flag'] = bool(engine.LLM_HOLDER['llm']) and bool(self.cfg.get('llm_enabled', True))
        if args.demo:
            # Even a configured provider in a demo must never perform a cloud request.
            engine.llm_post = demo_llm_reply
            engine.LLM_HOLDER['llm'] = {'key': 'demo', 'base': 'demo', 'model': 'demo', 'provider': 'glm'}
            engine.LLM_ON['flag'] = False
        engine.STATE.update(source='demo' if args.demo else args.source,
                            save_on=engine.SAVE['flag'], status='idle', elapsed='00:00',
                            llm=(engine.LLM_HOLDER['llm'] or {}).get('model', 'off'))
        engine.SESSION['begin'] = self.begin
        self.explainer_thread = None
        if not args.demo:
            self.explainer_thread = threading.Thread(target=engine.explainer_loop, args=(self.cfg,), daemon=True)
            self.explainer_thread.start()

    def runtime_fields(self, state):
        c = self.c
        elapsed = '00:00' if not c.SESSION['started'] else (
            state.get('elapsed') if state['status'] in ('stopped', 'error') else c.fmt_elapsed())
        state.update(elapsed=elapsed, started=c.SESSION['started'], paused=c.PAUSE['flag'],
                     save_on=c.SAVE['flag'], llm_on=c.LLM_ON['flag'],
                     llm_ready=bool(c.LLM_HOLDER['llm']),
                     provider=(c.LLM_HOLDER['llm'] or {}).get('provider', self.cfg.get('llm_provider', 'glm')))
        return state

    def status(self):
        with self.c.STATE.lock:
            d = self.c.STATE.d
            state = copy.deepcopy({k: v for k, v in d.items() if k not in ('lines', 'cards', 'reviews', 'report_history')})
            state.update(line_count=len(d['lines']), card_count=len(d['cards']), review_count=len(d['reviews']))
        return self.runtime_fields(state)

    def health(self):
        return {'service': 'lecture-companion', 'api_version': API_VERSION,
                'backend_version': BACKEND_VERSION, 'session_id': self.c.SESSION_ID,
                'pid': os.getpid(), 'ready': True, 'demo': self.args.demo,
                'closing': self.closing, 'safe_to_exit': self.exit_ready.is_set(),
                'shutdown_error': self.shutdown_error,
                'capabilities': ['delta-state', 'idempotency', 'manual-start', 'graceful-shutdown',
                                 'legacy-web', 'glm', 'deepseek']}

    def settings(self):
        cfg = learning.read_config(self.c.data_root())
        result = learning.public_config(cfg)
        result.update(llm_enabled=self.c.LLM_ON['flag'], save_media=self.c.SAVE['flag'],
                      cloud_disabled=self.args.no_llm or self.args.demo, report_archive=True)
        return result

    def begin(self):
        c = self.c
        with c.BEGIN_LOCK:
            if c.STOP['flag'] or self.closing:
                raise APIError('lesson_finished', '本节课已结束，请启动新的后端进程开始下一节。', 409)
            if c.SESSION['started']:
                return False
            if self.args.source == 'file' and not self.args.demo and not self.args.file.is_file():
                raise ValueError('音频文件不存在。')
            c.T0 = time.time()
            c.ASR_DONE.clear()
            c.SESSION['started'] = True
            c.STATE.update(started=True, status='starting', note='', partial='', elapsed='00:00',
                           started_at=c.datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
            c.ASR_THREAD = threading.Thread(target=self._recognize, daemon=True)
            c.ASR_THREAD.start()
            return True

    def _recognize(self):
        c, args = self.c, self.args
        source = None
        try:
            if args.demo:
                c.STATE.update(status='running', engine='演示数据（未采集麦克风）')
                for text in ('今天讨论学习率与梯度下降。', '学习率过大可能让优化过程震荡。',
                             '接下来比较 batch size 与 AdamW。'):
                    while c.PAUSE['flag'] and not c.STOP['flag']:
                        time.sleep(.02)
                    if c.STOP['flag']:
                        break
                    c.commit_text(text)
                    time.sleep(.08)
                while not c.STOP['flag']:
                    time.sleep(.02)
            else:
                model_dir = args.model_dir or c.find_model_dir(self.cfg)
                if args.source == 'file':
                    source = c.gen_file(args.file)
                elif (args.capture or self.cfg.get('capture', 'sounddevice')) == 'ffmpeg':
                    source = c.gen_ffmpeg(args.ffmpeg_device or self.cfg.get('ffmpeg_device', '0'))
                else:
                    source = c.gen_sounddevice(args.device)
                if args.source != 'file' and c.SAVE['flag']:
                    c.STATE.update(save_file=str(c.RECORDER.start()))
                c.run_asr(source, model_dir, args.threads or int(self.cfg.get('threads', 4)),
                          self.cfg, args.throttle)
            c.STATE.update(status='stopped', partial='', elapsed=c.fmt_elapsed())
        except BaseException as exc:
            c.STATE.update(status='error', note='语音识别未能运行：' + str(exc)[:160], elapsed=c.fmt_elapsed())
        finally:
            try:
                if source is not None and hasattr(source, 'close'):
                    source.close()
            finally:
                c.RECORDER.stop()
                c.ASR_DONE.set()
                c.persist_session()

    def finish(self, summarize=True):
        return self.c.finish_session(asr_timeout=self.args.asr_stop_timeout, summarize=summarize)

    def request_shutdown(self, summarize=True):
        with self.command_lock:
            if self.shutdown_job:
                with self.c.JOBS_LOCK:
                    job = self.c.JOBS.get(self.shutdown_job, {})
                    if job.get('status') != 'error':
                        return self.shutdown_job
            self.closing = True
            with self.c.BEGIN_LOCK:
                self.c.STOP['flag'] = True
            self.shutdown_error = ''
            self.shutdown_job = self.c.start_job('shutdown', lambda: self._shutdown(summarize))
            return self.shutdown_job

    def _shutdown(self, summarize):
        c = self.c
        try:
            self.finish(summarize=summarize)
            # Requests already accepted may still add learning records. Drain before exit.
            deadline = time.monotonic() + 120
            while True:
                with c.JOBS_LOCK:
                    pending = [j for j in c.JOBS.values() if j['kind'] != 'shutdown' and j['status'] == 'running']
                if not pending:
                    break
                if time.monotonic() >= deadline:
                    raise TimeoutError('仍有学习任务未完成；后端保持运行，请稍后重试退出。')
                time.sleep(.05)
            if self.explainer_thread:
                self.explainer_thread.join(timeout=95)
                if self.explainer_thread.is_alive():
                    raise TimeoutError('课堂解释任务尚未结束；后端保持运行，请稍后重试退出。')
            if c.ASR_THREAD:
                c.ASR_THREAD.join(timeout=2)
                if c.ASR_THREAD.is_alive():
                    raise TimeoutError('音频资源尚未释放；后端保持运行，请稍后重试退出。')
            path = c.save_notes() if c.SESSION['started'] else ''
            c.STOP['flag'] = True
            # 到这里已无运行中的报告任务；释放段级续传缓存再退出，进程不留常驻内存。
            c._REPORT_PIECE_CACHE.clear()
            self.exit_ready.set()
            return {'note_file': path, 'safe_to_exit': True}
        except Exception as exc:
            self.shutdown_error = str(exc)
            raise

    def action(self, handler, path, body):
        c = self.c
        if path in transcript_tools.PATHS:
            if self.closing:
                raise APIError('lesson_closed', '课堂正在结束，无法修改。', 409)
            return transcript_tools.action(c, path, body)
        if self.closing and path != '/shutdown':
            raise APIError('shutting_down', '正在保存并退出，请等待完成。', 409)
        if path == '/shutdown':
            return {'ok': True, 'job_id': self.request_shutdown(body.get('summarize', True))}
        if path == '/report':
            if self.args.no_llm:
                raise APIError('cloud_disabled', '后端以 --no-llm 启动，不能生成报告。', 409)
            if 'file' in body and not isinstance(body['file'], str):
                raise ValueError('file 必须是课堂记录名称字符串。')
            try:
                job_id = c.request_report(body.get('regenerate', False), file=body.get('file'))
            except FileNotFoundError:
                raise APIError('session_not_found', '课堂记录不存在。', 404)
            return {'ok': True, 'job_id': job_id}
        if path == '/sessions/merge':
            try:
                return c.merge_sessions(body.get('files'))
            except FileNotFoundError:
                raise APIError('session_not_found', '课堂记录不存在。', 404)
        if path == '/finish':
            with c.BEGIN_LOCK:
                started = c.SESSION['started']
                if started:
                    c.STOP['flag'] = True
            finish = (lambda: self.finish(body.get('summarize', True))) if started else (lambda: '')
            return {'ok': True, 'job_id': c.start_job('finish', finish)}
        if path in ('/pause', '/resume'):
            status = self.status()['status']
            if status not in ('running', 'paused') or c.STOP['flag']:
                raise APIError('invalid_state', '当前课堂未在录音，不能暂停或继续。', 409)
        if path == '/save' and c.SESSION['started'] and self.status()['status'] in ('stopped', 'error', 'finishing'):
            raise APIError('invalid_state', '本节课已停止采集，不能切换音频保存。', 409)
        if path == '/save' and self.args.demo and body.get('on'):
            raise APIError('demo_mode', '演示模式不会保存音频。', 409)
        if path in ('/settings/test', '/ask') and self.args.no_llm and not self.args.demo:
            raise APIError('cloud_disabled', '后端以 --no-llm 启动，未启用模型调用。', 409)
        if path in ('/settings', '/llm') and body.get('on', path == '/settings') and self.args.no_llm:
            raise APIError('cloud_disabled', '后端以 --no-llm 启动，不能开启模型调用。', 409)
        result = c.Handler.action(handler, path, body)
        if path == '/settings':
            self.cfg = learning.read_config(c.data_root())
        return result

    def dispatch(self, handler, path, body, key=None):
        # Serializes acceptance, not recognition or model execution.
        with self.command_lock:
            signature = json.dumps([path, body], sort_keys=True, ensure_ascii=False)
            if key and key in self.requests:
                old_signature, result = self.requests[key]
                if signature != old_signature:
                    raise APIError('idempotency_conflict', '同一个请求标识不能用于不同的操作。', 409)
                return copy.deepcopy(result)
            result = self.action(handler, path, body)
            if key:
                self.requests[key] = (signature, copy.deepcopy(result))
                while len(self.requests) > 256:
                    self.requests.popitem(last=False)
            return result


def handler_class(runtime):
    c = runtime.c

    class NativeHandler(c.Handler):
        def allowed_host(self):
            port = self.server.server_port
            if self.headers.get('Host') not in (f'127.0.0.1:{port}', f'localhost:{port}'):
                self.json({'ok': False, 'error': {'code': 'invalid_host', 'message': '仅接受本机后端地址。'}}, 403)
                return False
            return True

        def success(self, value):
            self.json({'ok': True, 'api_version': API_VERSION, **value})

        def failure(self, exc):
            self.json({'ok': False, 'api_version': API_VERSION,
                       'error': {'code': getattr(exc, 'code', 'invalid_request'), 'message': str(exc)[:250]}},
                      getattr(exc, 'status', 400))

        def reading_asset(self, path):
            # Keep the root anchored under STATIC, even if reading itself is a symlink.
            root = c.STATIC.resolve() / 'reading'
            try:
                relative = unquote(path[len('/reading/'):], errors='strict') or 'index.html'
                if '\\' in relative or '..' in Path(relative).parts:
                    raise ValueError('invalid path')
                asset = (root / relative).resolve(strict=True)
                asset.relative_to(root)  # Component-aware; also rejects escaping symlinks.
                if not asset.is_file():
                    raise ValueError('not a file')
                body = asset.read_bytes()
            except (OSError, ValueError, RuntimeError):
                return self.failure(APIError('not_found', '阅读资源不存在。', 404))
            mime = {'.html': 'text/html; charset=utf-8', '.css': 'text/css; charset=utf-8',
                    '.js': 'text/javascript; charset=utf-8', '.mjs': 'text/javascript; charset=utf-8',
                    '.woff': 'font/woff', '.woff2': 'font/woff2', '.ttf': 'font/ttf',
                    '.otf': 'font/otf'}.get(asset.suffix.lower())
            self._send(body, mime or mimetypes.guess_type(asset.name)[0] or 'application/octet-stream')

        def do_GET(self):
            if not self.allowed_host():
                return
            parsed = urlparse(self.path)
            path, query = parsed.path, parse_qs(parsed.query)
            if path == '/reading':
                self.send_response(308)
                self.send_header('Location', '/reading/' + ('?' + parsed.query if parsed.query else ''))
                self.send_header('Content-Length', '0')
                self.end_headers()
                return
            if path.startswith('/reading/'):
                return self.reading_asset(path)
            if not path.startswith('/api/v1/') and path != '/health':
                return super().do_GET()
            try:
                if path in ('/health', '/api/v1/health'):
                    self.success(runtime.health())
                elif path == '/api/v1/status':
                    self.success({'state': runtime.status()})
                elif path == '/api/v1/state':
                    def integer(name, default, minimum, maximum=None):
                        value = int(query.get(name, [str(default)])[0])
                        if value < minimum or (maximum is not None and value > maximum):
                            raise ValueError('无效的分页参数：' + name)
                        return value
                    delta = c.STATE.delta(query.get('session_id', [None])[0],
                        integer('after_line', 0, 0), integer('revision', -1, -1), integer('limit', 200, 1, 1000))
                    runtime.runtime_fields(delta['state'])
                    if delta['lines'] or delta['updated_lines']:
                        recording_access.enrich(c.data_root(), {'session_ts': c.SESSION_TS, 'lines': delta['lines']+delta['updated_lines']})
                    self.success(delta)
                elif path == '/api/v1/audio':
                    snap = c.load_session(query['file'][0]) if query.get('file') else c.STATE.snapshot()
                    recording_access.serve(self, c.data_root(), snap, query.get('recording', [''])[0])
                elif path == '/api/v1/settings':
                    self.success(runtime.settings())
                elif path == '/api/v1/sessions':
                    sessions = c.session_list()
                    # total_bytes 只加在这层包装上：旧网页 /sessions 直接消费 session_list() 的数组。
                    self.success({'sessions': sessions,
                                  'total_bytes': sum(r.get('recordings_bytes', 0) for r in sessions)})
                elif path == '/api/v1/session':
                    # SessionMissing 自带 404 session_not_found 语义，与
                    # /notes.md、/audio、/report 的缺文件语义统一；名字非法仍是 400。
                    self.success({'session': c.load_session(query.get('file', [''])[0])})
                elif path == '/api/v1/report':
                    with c.REPORT_LOCK:
                        snap = c.load_session(query['file'][0]) if query.get('file') else c.STATE.snapshot()
                        report = snap.get('report', c.reporting.empty_report())
                        if query.get('file') and report.get('status') == 'running' and query['file'][0] != c.SESSION_TS:
                            with c.JOBS_LOCK:
                                running = any(j.get('key') == 'report:' + query['file'][0]
                                              and j['status'] == 'running' for j in c.JOBS.values())
                            if not running:
                                report = dict(report, status='error', error='上次报告生成中断。原有内容已保留。')
                    self.success({'report': report})
                elif path == '/api/v1/jobs':
                    job_id = query.get('id', [''])[0]
                    with c.JOBS_LOCK:
                        job = copy.deepcopy(c.JOBS.get(job_id))
                    if job is None:
                        raise APIError('job_not_found', '任务不存在或已过期。', 404)
                    self.success({'job_id': job_id, **job})
                elif path == '/api/v1/notes.md':
                    snap = c.load_session(query['file'][0]) if query.get('file') else c.STATE.snapshot()
                    self._send(c.build_notes_markdown(snap=snap).encode(), 'text/markdown; charset=utf-8', download=True)
                else:
                    raise APIError('not_found', '接口不存在。', 404)
            except (ValueError, KeyError, TypeError) as exc:
                self.failure(exc)
            except OSError:
                self.failure(APIError('storage_error', '无法读取记录，请检查数据目录。', 500))
            except Exception:
                # 与 do_POST 的 500 语义对齐：未预期异常也回 JSON，不让连接裸断。
                # stdout 是机器可读的生命周期流；异常栈写 stderr，原生端 backendLog 会收录。
                traceback.print_exc(file=sys.stderr)
                self.failure(APIError('internal_error', '读取失败，请检查后端日志。', 500))

        def action(self, path, body):
            # The old HTML client uses the same runtime and shutdown semantics.
            return runtime.dispatch(self, path, body)

        def do_POST(self):
            if not self.allowed_host():
                return
            parsed = urlparse(self.path)
            if not parsed.path.startswith('/api/v1/'):
                return super().do_POST()
            origin = self.headers.get('Origin')
            if origin and urlparse(origin).netloc != self.headers.get('Host'):
                return self.failure(APIError('invalid_origin', '请求来源不匹配。', 403))
            try:
                if parsed.query:
                    raise ValueError('操作接口不接受查询参数。')
                path = parsed.path[len('/api/v1'):]
                if path not in ('/start', '/pause', '/resume', '/save', '/llm', '/settings', '/settings/test',
                                '/review', '/review/update', '/ask', '/finish', '/shutdown', '/report',
                                '/sessions/merge') + transcript_tools.PATHS:
                    raise APIError('not_found', '接口不存在。', 404)
                body = self._read_json()
                for field in ('on', 'done', 'summarize', 'regenerate'):
                    if field in body and not isinstance(body[field], bool):
                        raise ValueError(field + ' 必须是布尔值。')
                for field in ('line_id', 'card_id'):
                    if field in body and not (path == '/note' and body[field] is None) and (type(body[field]) is not int or body[field] < 1):
                        raise ValueError(field + ' 必须是正整数。')
                if path in ('/save', '/llm') and 'on' not in body:
                    raise ValueError('缺少 on。')
                key = self.headers.get('Idempotency-Key')
                if key is not None and (not key.strip() or len(key) > 128):
                    raise ValueError('Idempotency-Key 应为 1–128 个字符。')
                self.success(runtime.dispatch(self, path, body, key))
            except (ValueError, KeyError, TypeError) as exc:
                self.failure(exc)
            except Exception:
                # stdout 是机器可读的生命周期流；异常栈写 stderr，原生端 backendLog 会收录。
                traceback.print_exc(file=sys.stderr)
                self.failure(APIError('internal_error', '操作失败，请检查后端日志与存储空间。', 500))

    return NativeHandler


def main(argv=None):
    args = options(argv)
    # stdout is a machine-readable lifecycle stream. Model/runtime logs use stderr.
    output = sys.stdout
    with contextlib.redirect_stdout(sys.stderr):
        runtime = BackendRuntime(args)
        httpd = LocalHTTPServer(('127.0.0.1', args.port), handler_class(runtime))
        httpd.daemon_threads = True
        thread = threading.Thread(target=httpd.serve_forever, kwargs={'poll_interval': .1}, daemon=True)
        thread.start()
        print(json.dumps({'event': 'ready', **runtime.health(),
                          'base_url': f'http://127.0.0.1:{httpd.server_port}',
                          'data_dir': str(runtime.c.data_root())}), file=output, flush=True)
        signaled = threading.Event()
        def on_signal(_number, _frame):
            signaled.set()
        signal.signal(signal.SIGTERM, on_signal)
        signal.signal(signal.SIGINT, on_signal)
        last_parent_check = 0.0
        try:
            while not runtime.exit_ready.wait(.1):
                if args.parent_pid and time.monotonic() - last_parent_check > 1:
                    last_parent_check = time.monotonic()
                    try:
                        os.kill(args.parent_pid, 0)
                    except ProcessLookupError:
                        signaled.set()
                    except PermissionError:
                        pass
                if signaled.is_set():
                    signaled.clear()
                    runtime.request_shutdown()
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=2)
        print(json.dumps({'event': 'stopped', 'session_id': runtime.c.SESSION_ID,
                          'safe_to_exit': True}), file=output, flush=True)


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(json.dumps({'event': 'startup_error', 'error': str(exc)[:250]}), flush=True)
        sys.exit(1)
