import concurrent.futures
import contextlib
import importlib.util
import http.client
import io
import json
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from http.server import ThreadingHTTPServer

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import native_backend as native


def fresh_engine():
    spec = importlib.util.spec_from_file_location('isolated_companion', ROOT / 'companion.py')
    engine = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(engine)
    return engine


class NativeBackendTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.c = fresh_engine()
        self.runtime = native.BackendRuntime(native.options(['--demo', '--data-dir', self.tmp.name,
                                                            '--asr-stop-timeout', '.1']), self.c)
        self.server = native.LocalHTTPServer(('127.0.0.1', 0), native.handler_class(self.runtime))
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': .01}, daemon=True)
        self.thread.start()
        self.base = 'http://127.0.0.1:' + str(self.server.server_port)

    def tearDown(self):
        self.c.STOP['flag'] = True
        if self.c.ASR_THREAD:
            self.c.ASR_THREAD.join(3)
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)
        self.tmp.cleanup()

    def request(self, path, body=None, key=None, headers=None):
        headers = dict(headers or {})
        if key:
            headers['Idempotency-Key'] = key
        data = None if body is None else json.dumps(body).encode()
        if data is not None:
            headers['Content-Type'] = 'application/json'
        req = Request(self.base + path, data=data, headers=headers)
        try:
            with urlopen(req, timeout=4) as response:
                raw = response.read().decode()
                return response.status, json.loads(raw) if 'json' in response.headers.get('Content-Type', '') else raw
        except HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def job(self, job_id):
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            _, job = self.request('/api/v1/jobs?id=' + job_id)
            if job['status'] != 'running':
                return job
            time.sleep(.01)
        self.fail('job did not finish')

    def start_demo(self):
        self.assertEqual(self.request('/api/v1/start', {})[0], 200)
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            state = self.runtime.status()
            if state['line_count'] == 3 and state['card_count'] == 4:
                return
            time.sleep(.01)
        self.fail('demo did not produce transcript')

    def test_idle_startup_and_shutdown_do_not_open_mic_or_create_lesson(self):
        with patch.object(self.c, 'gen_sounddevice') as microphone:
            _, h = self.request('/health')
            self.assertTrue(h['ready'])
            self.assertEqual(self.runtime.status()['status'], 'idle')
            self.assertFalse(self.runtime.status()['started'])
            self.assertIsNone(self.c.RECORDER.wf)
            _, response = self.request('/api/v1/shutdown', {})
            self.assertEqual(self.job(response['job_id'])['status'], 'done')
            self.assertTrue(self.runtime.exit_ready.is_set())
            microphone.assert_not_called()
        self.assertFalse((self.root / 'notes').exists())
        self.assertFalse((self.root / 'sessions').exists())

    def test_delta_pagination_mutations_and_restart_reset(self):
        self.start_demo()
        _, first = self.request('/api/v1/state?limit=2')
        self.assertTrue(first['reset'])
        self.assertTrue(first['has_more'])
        self.assertEqual([x['id'] for x in first['lines']], [1, 2])
        cursor = '?session_id=%s&after_line=%s&revision=%s' % (
            first['session_id'], first['next_line'], first['revision'])
        _, second = self.request('/api/v1/state' + cursor)
        self.assertFalse(second['reset'])
        self.assertEqual([x['id'] for x in second['lines']], [3])
        self.assertIsNone(second['cards'])
        self.assertIsNone(second['reviews'])
        cursor = '?session_id=%s&after_line=3&revision=%s' % (first['session_id'], second['revision'])
        _, unchanged = self.request('/api/v1/state' + cursor)
        self.assertEqual(unchanged['lines'], [])
        self.c.add_review({'line_id': 2, 'title': '为什么震荡'})
        _, changed = self.request('/api/v1/state' + cursor)
        self.assertEqual(len(changed['reviews']), 1)
        self.assertEqual(changed['lines'], [])
        for query in ('?session_id=old&after_line=3&revision=999',
                      '?session_id=%s&after_line=999&revision=0' % first['session_id']):
            _, reset = self.request('/api/v1/state' + query)
            self.assertTrue(reset['reset'])
            self.assertEqual(reset['lines'][0]['id'], 1)

    def test_idle_delta_size_is_bounded_by_changes_not_lesson_length(self):
        with self.c.STATE.lock:
            self.c.STATE.d['lines'] = [{'id': i+1, 't': '00:01', 'text': '甲'*100} for i in range(10000)]
        _, result = self.request('/api/v1/state?session_id=%s&after_line=10000&revision=0' % self.c.SESSION_ID)
        self.assertEqual(result['lines'], [])
        self.assertIsNone(result['cards'])
        self.assertLess(len(json.dumps(result).encode()), 5000)
        self.assertEqual(result['state']['line_count'], 10000)

    def test_delta_return_values_cannot_mutate_live_state(self):
        self.c.commit_text('学习率')
        snap = self.c.STATE.delta()
        snap['lines'][0]['text'] = 'changed'
        snap['cards'][0]['occurrences'].clear()
        original = self.c.STATE.snapshot()
        self.assertEqual(original['lines'][0]['text'], '学习率')
        self.assertTrue(original['cards'][0]['occurrences'])

    def test_invalid_pagination_and_boolean_are_rejected(self):
        for query in ('?limit=0', '?limit=1001', '?after_line=-1', '?revision=-2', '?limit=nan'):
            self.assertEqual(self.request('/api/v1/state'+query)[0], 400)
        for body in ({'on': 'false'}, {'on': 0}, {}):
            self.assertEqual(self.request('/api/v1/save', body)[0], 400)
        self.assertEqual(self.request('/api/v1/review', {'line_id': True})[0], 400)

    def test_host_and_cross_origin_checks(self):
        self.assertEqual(self.request('/health', headers={'Host': 'other.example'})[0], 403)
        self.assertEqual(self.request('/api/v1/start', {}, headers={'Origin': 'https://other.example'})[0], 403)
        self.assertFalse(self.c.SESSION['started'])

    def test_idempotent_start_under_concurrency(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: self.request('/api/v1/start', {}, key='start-1'), range(8)))
        self.assertTrue(all(code == 200 for code, _ in results))
        self.assertTrue(all(r == results[0][1] for _, r in results))
        self.assertEqual(self.request('/api/v1/finish', {}, key='start-1')[0], 409)

    def test_idempotent_ask_does_not_rebill_after_completion(self):
        self.start_demo()
        _, r = self.request('/api/v1/review', {'line_id': 1})
        calls = []
        self.c.llm_post = lambda *a, **k: calls.append(1) or '固定解释'
        body = {'review_id': r['review']['id'], 'question': '为什么'}
        _, accepted = self.request('/api/v1/ask', body, key='ask-1')
        self.assertEqual(self.job(accepted['job_id'])['status'], 'done')
        _, replay = self.request('/api/v1/ask', body, key='ask-1')
        self.assertEqual(replay, accepted)
        self.assertEqual(calls, [1])
        self.assertEqual(len(self.c.STATE.snapshot()['reviews'][0]['messages']), 2)

    def test_finish_keeps_service_available_and_exports_history(self):
        self.start_demo()
        _, result = self.request('/api/v1/finish', {'summarize': False})
        self.assertEqual(self.job(result['job_id'])['status'], 'done')
        self.assertFalse(self.runtime.exit_ready.is_set())
        self.assertEqual(self.request('/health')[0], 200)
        self.assertEqual(self.request('/api/v1/start', {})[0], 409)
        _, records = self.request('/api/v1/sessions')
        name = records['sessions'][0]['file']
        _, session = self.request('/api/v1/session?file=' + name)
        self.assertEqual(len(session['session']['lines']), 3)
        _, markdown = self.request('/api/v1/notes.md?file=' + name)
        self.assertIn('AdamW', markdown)
        self.assertEqual(self.request('/api/v1/session?file=../../config')[0], 400)
        self.assertEqual(self.request('/api/v1/jobs?id=missing')[0], 404)

    def test_idle_pause_resume_and_save_do_not_create_recording(self):
        self.assertEqual(self.request('/api/v1/pause', {})[0], 409)
        self.assertEqual(self.request('/api/v1/resume', {})[0], 409)
        # Check the common legacy handler's fix, outside demo audio guard.
        self.runtime.args.demo = False
        self.assertEqual(self.request('/api/v1/save', {'on': True})[0], 200)
        self.assertIsNone(self.c.RECORDER.wf)
        self.assertFalse((self.root/'recordings').exists())

    def test_settings_preserve_both_provider_keys_and_hide_secrets(self):
        cfg = {'llm': {'api_key':'glm-private', 'base_url':'https://example.test/coding/v4', 'model':'glm-custom'},
               'llm_profiles': {'deepseek': {'api_key':'ds-private', 'base_url':'https://api.deepseek.com', 'model':'ds-custom'}}}
        learning = self.c.learning
        learning.save_config(self.root, cfg)
        for provider in ('deepseek', 'glm'):
            _, result = self.request('/api/v1/settings', {'provider': provider, 'api_key': '', 'on': False})
            self.assertNotIn('private', json.dumps(result))
        saved = learning.read_config(self.root)
        self.assertEqual(learning.profiles(saved)['glm']['api_key'], 'glm-private')
        self.assertEqual(learning.profiles(saved)['deepseek']['api_key'], 'ds-private')
        self.assertEqual(learning.profiles(saved)['glm']['base_url'], 'https://example.test/coding/v4')
        _, public = self.request('/api/v1/settings')
        self.assertIs(public['report_archive'], True)
        self.assertNotIn('private', json.dumps(public))

    def test_no_llm_cannot_be_enabled_through_either_api(self):
        self.runtime.args.demo = False
        self.runtime.args.no_llm = True
        for path in ('/api/v1/llm', '/llm'):
            self.assertIn(self.request(path, {'on': True})[0], (400, 409))
        self.assertEqual(self.request('/api/v1/settings/test', {})[0], 409)

    def test_shutdown_waits_for_accepted_answer_and_persists_it(self):
        self.start_demo()
        _, review = self.request('/api/v1/review', {'line_id': 1})
        entered, release = threading.Event(), threading.Event()
        def slow(*_args, **_kw):
            entered.set()
            release.wait(2)
            return '退出前完成的解释'
        self.c.llm_post = slow
        _, ask = self.request('/api/v1/ask', {'review_id': review['review']['id'], 'question': '解释'})
        self.assertTrue(entered.wait(1))
        _, shutdown = self.request('/api/v1/shutdown', {'summarize': False})
        time.sleep(.05)
        self.assertFalse(self.runtime.exit_ready.is_set())
        self.assertEqual(self.request('/api/v1/review', {'title': 'late'})[0], 409)
        release.set()
        self.assertEqual(self.job(ask['job_id'])['status'], 'done')
        self.assertEqual(self.job(shutdown['job_id'])['status'], 'done')
        data = json.loads(next((self.root/'sessions').glob('*.json')).read_text())
        self.assertEqual(data['reviews'][0]['messages'][-1]['content'], '退出前完成的解释')

    def test_timeout_does_not_claim_safe_exit_and_can_retry(self):
        self.c.SESSION['started'] = True
        self.c.commit_text('已保存的第一句')
        release = threading.Event()
        def tail():
            release.wait(3)
            self.c.commit_text('最后一句')
            self.c.ASR_DONE.set()
        self.c.ASR_THREAD = threading.Thread(target=tail, daemon=True)
        self.c.ASR_THREAD.start()
        _, response = self.request('/api/v1/shutdown', {'summarize': False})
        self.assertEqual(self.job(response['job_id'])['status'], 'error')
        self.assertFalse(self.runtime.exit_ready.is_set())
        self.assertTrue(self.runtime.health()['shutdown_error'])
        release.set()
        self.c.ASR_THREAD.join(1)
        _, response = self.request('/api/v1/shutdown', {'summarize': False})
        self.assertEqual(self.job(response['job_id'])['status'], 'done')
        notes = next((self.root/'notes').glob('*.md')).read_text()
        self.assertIn('最后一句', notes)

    def test_storage_failure_does_not_claim_safe_exit(self):
        self.start_demo()
        with patch.object(self.c, 'save_notes', side_effect=OSError('disk full')):
            _, response = self.request('/api/v1/shutdown', {'summarize': False})
            self.assertEqual(self.job(response['job_id'])['status'], 'error')
            self.assertFalse(self.runtime.exit_ready.is_set())
        _, retry = self.request('/api/v1/shutdown', {'summarize': False})
        self.assertEqual(self.job(retry['job_id'])['status'], 'done')

    def test_strict_persistence_propagates_disk_errors(self):
        with patch.object(Path, 'mkdir', side_effect=OSError('disk full')):
            self.assertIsNone(self.c.persist_session())
            with self.assertRaises(OSError):
                self.c.persist_session(strict=True)

    def test_failed_atomic_write_leaves_no_tmp_residue(self):
        # 写盘失败（如磁盘满）后不得残留 *.tmp：与 write_report 的清理模式统一。
        self.c.commit_text('第一句')
        self.c.SAVE['flag'] = True
        self.write_session_fixture('20261021-193609-987133', '2026-10-21 19:36', '10:00',
                                   [{'id': 1, 't': '00:10', 'text': '第一句'}])
        self.write_session_fixture('20261021-195755-416285', '2026-10-21 19:57', '05:00',
                                   [{'id': 1, 't': '00:05', 'text': '第二句'}])
        def boom(_self, _target):
            raise OSError('disk full')
        # write_text 抛错时 .tmp 还没创建，无从证明清理；用 replace 失败（.tmp 已落盘）考验 finally。
        with patch.object(Path, 'replace', boom):
            self.c.persist_session()  # 非 strict：静默失败
            with self.assertRaises(OSError):
                self.c.persist_transcript(strict=True)
            with self.assertRaises(OSError):
                self.c.save_notes()
            with self.assertRaises(OSError):
                self.c.merge_sessions(['20261021-193609-987133', '20261021-195755-416285'])
        for folder in ('sessions', 'recordings', 'notes'):
            self.assertEqual(list((self.root / folder).glob('*.tmp')), [])

    def test_shutdown_drains_background_explainer(self):
        released = threading.Event()
        worker = threading.Thread(target=lambda: released.wait(3), daemon=True)
        self.runtime.explainer_thread = worker
        worker.start()
        _, response = self.request('/api/v1/shutdown', {})
        time.sleep(.05)
        self.assertFalse(self.runtime.exit_ready.is_set())
        released.set()
        self.assertEqual(self.job(response['job_id'])['status'], 'done')

    def test_start_failure_is_visible_and_backend_survives(self):
        self.runtime.args.demo = False
        self.runtime.args.model_dir = self.root
        with patch.object(self.c, 'run_asr', side_effect=PermissionError('microphone denied')):
            self.assertEqual(self.request('/api/v1/start', {})[0], 200)
            self.assertTrue(self.c.ASR_DONE.wait(2))
        state = self.runtime.status()
        self.assertEqual(state['status'], 'error')
        self.assertIn('microphone denied', state['note'])
        self.assertEqual(self.request('/health')[0], 200)
        _, shutdown = self.request('/api/v1/shutdown', {'summarize': False})
        self.assertEqual(self.job(shutdown['job_id'])['status'], 'done')

    def test_internal_error_logs_traceback_and_returns_500(self):
        err = io.StringIO()
        with patch.object(self.runtime, 'dispatch', side_effect=RuntimeError('backend boom')), \
                contextlib.redirect_stderr(err):
            code, body = self.request('/api/v1/start', {})
        self.assertEqual(code, 500)
        self.assertEqual(body['error']['code'], 'internal_error')
        self.assertIn('操作失败，请检查后端日志', body['error']['message'])
        # “请检查后端日志”必须真的有日志可查：stderr 应收录完整异常栈。
        self.assertIn('Traceback', err.getvalue())
        self.assertIn('RuntimeError: backend boom', err.getvalue())

    def test_get_internal_error_logs_traceback_and_returns_500(self):
        # do_GET 与 do_POST 对齐：未预期异常返回 JSON 500，不让连接裸断。
        err = io.StringIO()
        with patch.object(self.runtime, 'status', side_effect=RuntimeError('state boom')), \
                contextlib.redirect_stderr(err):
            code, body = self.request('/api/v1/status')
        self.assertEqual(code, 500)
        self.assertEqual(body['error']['code'], 'internal_error')
        self.assertIn('读取失败，请检查后端日志', body['error']['message'])
        self.assertIn('Traceback', err.getvalue())
        self.assertIn('RuntimeError: state boom', err.getvalue())

    def test_request_body_and_text_limits(self):
        self.c.commit_text('原句')
        # 30000 字符 ASCII：旧 20000 字节墙下必失败，新墙下必须成功（单段字符上限内）。
        code, result = self.request('/api/v1/line/update', {'line_id': 1, 'text': 'x' * 30000})
        self.assertEqual(code, 200, result)
        self.assertEqual(len(result['line']['text']), 30000)
        # 6000 汉字同样成功（旧墙按转义字节已会误拒）。
        code, result = self.request('/api/v1/line/update', {'line_id': 1, 'text': '甲' * 6000})
        self.assertEqual(code, 200, result)
        # 超过字节墙：返回明确的 request_too_long 与上限数值，不再是泛化 invalid_request。
        code, body = self.request('/api/v1/line/update', {'line_id': 1, 'text': '😀' * 40000})
        self.assertEqual(code, 400)
        self.assertEqual(body['error']['code'], 'request_too_long')
        self.assertIn(str(self.c._MAX_BODY_BYTES), body['error']['message'])
        # 字符契约与字节墙可区分：超 30000 字符（字节墙内）报 text_too_long。
        code, body = self.request('/api/v1/line/update', {'line_id': 1, 'text': 'x' * 30001})
        self.assertEqual(code, 400)
        self.assertEqual(body['error']['code'], 'text_too_long')

    def test_malformed_content_length_is_a_clean_400(self):
        # Content-Length 非数字不得把 int() 的内部解析信息泄漏给客户端。
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_port)
        try:
            connection.request('POST', '/api/v1/llm', body=b'{}', headers={'Content-Length': '12ab'})
            response = connection.getresponse()
            payload = json.loads(response.read())
        finally:
            connection.close()
        self.assertEqual(response.status, 400)
        self.assertEqual(payload['error']['code'], 'invalid_request')
        self.assertEqual(payload['error']['message'], '请求头 Content-Length 无效。')

    def reading_fixture(self):
        self.c.STATIC = self.root / 'static'
        root = self.c.STATIC / 'reading'
        root.mkdir(parents=True)
        (root/'index.html').write_text('<html>reader</html>')
        return root

    def test_reading_assets_support_nested_files_and_mime_types(self):
        root = self.reading_fixture()
        assets = {
            'index.html': (b'<html>reader</html>', 'text/html'),
            'bridge.js': (b'window.reader = {};', 'text/javascript'),
            'katex/katex.min.css': (b'@font-face {}', 'text/css'),
            'katex/fonts/KaTeX_Main-Regular.woff2': (b'font-fixture', 'font/woff2'),
            'katex/fonts/KaTeX_Main-Regular.woff': (b'font-fixture', 'font/woff'),
            'katex/fonts/KaTeX_Main-Regular.ttf': (b'font-fixture', 'font/ttf'),
            'icons/test.svg': (b'<svg/>', 'image/svg+xml'),
            'a.bin': (b'\x00\xff', 'application/octet-stream'),
        }
        for name, (body, mime) in assets.items():
            asset = root/name
            asset.parent.mkdir(parents=True, exist_ok=True)
            asset.write_bytes(body)
            with urlopen(self.base+'/reading/'+name+'?v=123') as response:
                self.assertEqual(response.status, 200)
                self.assertEqual(response.headers.get_content_type(), mime)
                self.assertEqual(response.read(), body)

    def test_reading_root_redirect_and_index(self):
        self.reading_fixture()
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_port)
        try:
            connection.request('GET', '/reading?v=2')
            response = connection.getresponse()
            self.assertEqual(response.status, 308)
            self.assertEqual(response.getheader('Location'), '/reading/?v=2')
            response.read()
        finally:
            connection.close()
        with urlopen(self.base+'/reading/') as response:
            self.assertEqual(response.read(), b'<html>reader</html>')

    def test_reading_missing_files_and_directories_return_404(self):
        root = self.reading_fixture()
        (root/'fonts').mkdir()
        for path in ('/reading/missing.js', '/reading/fonts/', '/reading/%00', '/reading/%ff'):
            code, body = self.request(path)
            self.assertEqual(code, 404, path)
            self.assertEqual(body['error']['code'], 'not_found')

    def test_reading_rejects_traversal_prefix_siblings_and_symlinks(self):
        root = self.reading_fixture()
        outside = self.c.STATIC/'reading-private'
        outside.mkdir()
        (outside/'secret.txt').write_text('private fixture')
        (root/'escape').symlink_to(outside, target_is_directory=True)
        (root/'escape.txt').symlink_to(outside/'secret.txt')
        for path in ('/reading/../reading-private/secret.txt',
                     '/reading/%2e%2e/reading-private/secret.txt',
                     '/reading/%2e%2e%2freading-private%2fsecret.txt',
                     '/reading/%2fetc/passwd', '/reading/escape/secret.txt',
                     '/reading/escape.txt', '/reading/..%5csecret.txt'):
            self.assertEqual(self.request(path)[0], 404, path)
        # A symlink replacing the route root must not expose an outside directory either.
        (self.c.STATIC/'reading').rename(self.c.STATIC/'original-reading')
        (self.c.STATIC/'reading').symlink_to(outside, target_is_directory=True)
        self.assertEqual(self.request('/reading/secret.txt')[0], 404)

    def test_sessions_report_recording_disk_usage(self):
        sessions = self.root / 'sessions'
        recordings = self.root / 'recordings'
        sessions.mkdir(parents=True)
        recordings.mkdir()
        plan = {'20261021-193609-987133': [4000, 1000], '20261021-195755-416285': [5000]}
        for ts, sizes in plan.items():
            (sessions / (ts + '.json')).write_text(json.dumps(
                {'started_at': ts, 'lines': [], 'reviews': [], 'session_id': 'sid-' + ts}),
                encoding='utf-8')
            for index, size in enumerate(sizes, 1):
                (recordings / ('lecture-%s-part%03d.wav' % (ts, index))).write_bytes(b'0' * size)
        # 一节没有任何录音文件的课：字段应为 0 而不是缺失。
        (sessions / '20261022-080000-000000.json').write_text(json.dumps(
            {'started_at': 'x', 'lines': [], 'reviews': [], 'session_id': 'sid-empty'}),
            encoding='utf-8')
        # 孤儿录音（无 session JSON）不计入任何行，也不计入 total_bytes。
        (recordings / 'lecture-20261015-100038.wav').write_bytes(b'0' * 1234)
        _, response = self.request('/api/v1/sessions')
        rows = {row['file']: row for row in response['sessions']}
        self.assertEqual(rows['20261021-193609-987133']['recordings_count'], 2)
        self.assertEqual(rows['20261021-193609-987133']['recordings_bytes'], 5000)
        self.assertEqual(rows['20261021-195755-416285']['recordings_count'], 1)
        self.assertEqual(rows['20261021-195755-416285']['recordings_bytes'], 5000)
        self.assertEqual(rows['20261022-080000-000000']['recordings_count'], 0)
        self.assertEqual(rows['20261022-080000-000000']['recordings_bytes'], 0)
        self.assertEqual(response['total_bytes'], 10000)
        # 旧网页端点直接消费 session_list() 的数组，行内新增字段不得破坏它。
        _, legacy = self.request('/sessions')
        self.assertIsInstance(legacy, list)
        self.assertEqual(len(legacy), 3)
        self.assertTrue(all('recordings_bytes' in row for row in legacy))

    def write_session_fixture(self, ts, started_at, elapsed, lines, cards=None,
                              reviews=None, notes=None, report=None, status='stopped'):
        sessions = self.root / 'sessions'
        sessions.mkdir(parents=True, exist_ok=True)
        data = {'status': status, 'started_at': started_at, 'elapsed': elapsed,
                'lines': lines, 'cards': cards or [], 'reviews': reviews or [],
                'notes': notes or [], 'removed_lines': [{'id': 99, 'revision': 1}],
                'session_id': 'sid-' + ts, 'session_ts': ts,
                'report': report if report is not None else
                          {'markdown': '', 'status': 'idle', 'generated_at': '', 'model': '', 'error': ''}}
        (sessions / (ts + '.json')).write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
        return data

    def test_sessions_list_reports_cards_and_report_status(self):
        self.write_session_fixture('20261021-193609-987133', '2026-10-21 19:36', '10:00',
            [{'id': 1, 't': '00:10', 'text': '讲学习率'}],
            cards=[{'id': 1, 'term': '学习率', 'cat': '基础', 'ex': '', 'why': '', 'src': 'glossary',
                    't': '00:10', 'created_at': '00:10', 'line_id': 1, 'occurrences': [], 'context': ''}],
            report={'markdown': 'done', 'status': 'done', 'generated_at': 'x', 'model': 'm', 'error': ''})
        self.write_session_fixture('20261022-080000-000000', '2026-10-22 08:00', '01:00',
            [{'id': 1, 't': '00:10', 'text': '没有卡片的课'}])
        _, response = self.request('/api/v1/sessions')
        rows = {row['file']: row for row in response['sessions']}
        self.assertEqual(rows['20261021-193609-987133']['cards'], 1)
        self.assertEqual(rows['20261021-193609-987133']['report'], 'done')
        self.assertEqual(rows['20261022-080000-000000']['cards'], 0)
        self.assertEqual(rows['20261022-080000-000000']['report'], 'idle')
        # 旧字段语义不变；旧网页数组消费不受新增字段影响。
        for row in rows.values():
            for field in ('file', 'started_at', 'lines', 'reviews', 'session_id'):
                self.assertIn(field, row)
        _, legacy = self.request('/sessions')
        self.assertIsInstance(legacy, list)
        self.assertEqual(len(legacy), 2)

    def test_session_missing_file_returns_404_and_bad_name_stays_400(self):
        code, body = self.request('/api/v1/session?file=20990101-000000-999999')
        self.assertEqual(code, 404)
        self.assertEqual(body['error']['code'], 'session_not_found')
        # 名字非法（非 [0-9-]+）仍是 400 invalid_request。
        code, body = self.request('/api/v1/session?file=../../config')
        self.assertEqual(code, 400)
        self.assertEqual(body['error']['code'], 'invalid_request')

    def test_archive_missing_file_returns_404_across_get_endpoints(self):
        # 带归档 file 参数的 GET 端点统一 404 session_not_found；名字非法统一 400。
        for path in ('/api/v1/session?file=20990101-000000-999999',
                     '/api/v1/notes.md?file=20990101-000000-999999',
                     '/api/v1/audio?file=20990101-000000-999999&recording=x.wav',
                     '/api/v1/report?file=20990101-000000-999999'):
            code, body = self.request(path)
            self.assertEqual(code, 404, path)
            self.assertEqual(body['error']['code'], 'session_not_found', path)
        for path in ('/api/v1/session?file=../../config',
                     '/api/v1/notes.md?file=../../config',
                     '/api/v1/audio?file=../../config&recording=x.wav',
                     '/api/v1/report?file=../../config'):
            code, body = self.request(path)
            self.assertEqual(code, 400, path)
            self.assertEqual(body['error']['code'], 'invalid_request', path)

    def test_merge_sessions_creates_new_file_and_keeps_sources(self):
        a = self.write_session_fixture(
            '20261021-193609-987133', '2026-10-21 19:36', '10:00',
            [{'id': 1, 't': '00:10', 'text': '第一句'},
             {'id': 2, 't': '01:00', 'text': '第二句'}],
            cards=[{'id': 1, 'term': '学习率', 'cat': '基础', 'ex': '解释', 'why': '', 'src': 'glossary',
                    't': '00:10', 'created_at': '00:10', 'line_id': 1,
                    'occurrences': [{'line_id': 1, 't': '00:10'}], 'context': ''}],
            reviews=[{'id': 'r-a', 'title': '为什么震荡', 't': '01:00', 'line_id': 2,
                      'pending_line': False, 'context': '第二句', 'background': '',
                      'explanation': '', 'messages': [], 'done': False}],
            notes=[{'id': 'n-a', 'line_id': 1, 'text': '笔记A', 'created_at': 'x', 'updated_at': 'x'}])
        b = self.write_session_fixture(
            '20261021-195755-416285', '2026-10-21 19:57', '05:00',
            [{'id': 1, 't': '00:05', 'text': 'B第一句'},
             {'id': 2, 't': '02:00', 'text': 'B第二句'}],
            cards=[{'id': 1, 'term': '学习率', 'cat': '基础', 'ex': '后来又讲了一次', 'why': '',
                    'src': 'glossary', 't': '00:05', 'created_at': '00:05', 'line_id': 1,
                    'occurrences': [{'line_id': 1, 't': '00:05'}], 'context': ''},
                   {'id': 2, 'term': 'AdamW', 'cat': '基础', 'ex': '', 'why': '', 'src': 'glossary',
                    't': '02:00', 'created_at': '02:00', 'line_id': 2, 'occurrences': [], 'context': ''}],
            reviews=[{'id': 'r-b', 'title': 'AdamW 是什么', 't': '02:00', 'line_id': 1,
                      'pending_line': False, 'context': 'B第一句', 'background': '',
                      'explanation': '', 'messages': [], 'done': False}],
            notes=[{'id': 'n-b', 'line_id': 2, 'text': '笔记B', 'created_at': 'x', 'updated_at': 'x'}])
        before = {p.name: p.read_bytes() for p in (self.root / 'sessions').glob('*.json')}
        # 故意倒序传入：后端必须按 started_at 升序拼接。
        code, result = self.request('/api/v1/sessions/merge',
                                    {'files': ['20261021-195755-416285', '20261021-193609-987133']},
                                    key='merge-1')
        self.assertEqual(code, 200)
        merged_name = result['file']
        self.assertTrue(merged_name)
        # 幂等重放不重复建文件，且返回同一结果。
        code2, replay = self.request('/api/v1/sessions/merge',
                                     {'files': ['20261021-195755-416285', '20261021-193609-987133']},
                                     key='merge-1')
        self.assertEqual((code2, replay), (code, result))
        self.assertEqual(len(list((self.root / 'sessions').glob('*.json'))), 3)
        # 源文件未被改动。
        after = {p.name: p.read_bytes() for p in (self.root / 'sessions').glob('*.json')}
        for name, payload in before.items():
            self.assertEqual(after[name], payload)
        # 端到端：合并产物出现在会话列表且可被加载。
        _, listing = self.request('/api/v1/sessions')
        row = next(r for r in listing['sessions'] if r['file'] == merged_name)
        self.assertEqual(row['lines'], 4)
        self.assertEqual(row['cards'], 2)
        code, response = self.request('/api/v1/session?file=' + merged_name)
        self.assertEqual(code, 200)
        session = response['session']
        self.assertEqual([line['id'] for line in session['lines']], [1, 2, 3, 4])
        self.assertEqual([line['source'] for line in session['lines']],
                         ['20261021-193609-987133', '20261021-193609-987133',
                          '20261021-195755-416285', '20261021-195755-416285'])
        # 时间戳累计偏移：A 保持原值；B 加上 A 的 10:00 时长。
        self.assertEqual([line['t'] for line in session['lines']],
                         ['00:10', '01:00', '10:05', '12:00'])
        # 卡片：同名术语去重合并 occurrences，id 重编 1..M，锚点重定向。
        self.assertEqual([card['id'] for card in session['cards']], [1, 2])
        rate = next(c for c in session['cards'] if c['term'] == '学习率')
        adamw = next(c for c in session['cards'] if c['term'] == 'AdamW')
        self.assertEqual(rate['line_id'], 1)
        self.assertEqual(rate['t'], '00:10')
        self.assertEqual(rate['occurrences'],
                         [{'line_id': 1, 't': '00:10'}, {'line_id': 3, 't': '10:05'}])
        self.assertEqual(adamw['line_id'], 4)
        self.assertEqual(adamw['t'], '12:00')
        # 复习锚点与时间戳随行迁移。
        reviews = {r['id']: r for r in session['reviews']}
        self.assertEqual(reviews['r-a']['line_id'], 2)
        self.assertEqual(reviews['r-a']['t'], '01:00')
        self.assertEqual(reviews['r-b']['line_id'], 3)
        self.assertEqual(reviews['r-b']['t'], '12:00')
        notes = {n['id']: n for n in session['notes']}
        self.assertEqual(notes['n-a']['line_id'], 1)
        self.assertEqual(notes['n-b']['line_id'], 4)
        # 全新标识与归档语义：全新 session_id、session_ts=新 stem、stopped、report idle。
        self.assertNotIn(session['session_id'], ('sid-20261021-193609-987133', 'sid-20261021-195755-416285'))
        self.assertEqual(session['session_ts'], merged_name)
        self.assertEqual(session['status'], 'stopped')
        self.assertEqual(session['report']['status'], 'idle')
        self.assertEqual(session['report_history'], [])
        self.assertEqual(session['removed_lines'], [])
        self.assertEqual(session['merged_from'],
                         ['20261021-193609-987133', '20261021-195755-416285'])
        # 合并产物可直接走现有归档报告管线（demo 确定性生成，不做真实云调用）。
        code, accepted = self.request('/api/v1/report', {'file': merged_name})
        self.assertEqual(code, 200)
        self.assertEqual(self.job(accepted['job_id'])['status'], 'done')
        _, report = self.request('/api/v1/report?file=' + merged_name)
        self.assertEqual(report['report']['status'], 'done')

    def test_merge_sessions_validates_input_and_missing_files(self):
        self.write_session_fixture('20261021-193609-987133', '2026-10-21 19:36', '10:00',
                                   [{'id': 1, 't': '00:10', 'text': '第一句'}])
        for files in (['20261021-193609-987133'],                     # 少于两节
                      ['20261021-193609-987133', '20261021-193609-987133'],  # 重复
                      ['20261021-193609-987133', '../../config'],      # 非法名
                      '20261021-193609-987133'):                       # 不是列表
            code, body = self.request('/api/v1/sessions/merge', {'files': files})
            self.assertEqual(code, 400, files)
            self.assertEqual(body['error']['code'], 'invalid_request')
        # 缺文件：404 session_not_found，且不落任何合并产物。
        code, body = self.request('/api/v1/sessions/merge',
                                  {'files': ['20261021-193609-987133', '20990101-000000-999999']})
        self.assertEqual(code, 404)
        self.assertEqual(body['error']['code'], 'session_not_found')
        self.assertEqual(len(list((self.root / 'sessions').glob('*.json'))), 1)

    def test_merged_session_audio_spans_resolvable_from_sources(self):
        ts_a = '20261021-193609-987133'
        recordings = self.root / 'recordings'
        recordings.mkdir(parents=True)
        (recordings / ('lecture-%s-part001.wav' % ts_a)).write_bytes(b'RIFF-fixture')
        self.write_session_fixture(ts_a, '2026-10-21 19:36', '10:00',
            [{'id': 1, 't': '00:10', 'text': '带录音的句子',
              'audio': [{'file': 'lecture-%s-part001.wav' % ts_a, 'start': 0.0,
                         'end': 1.0, 'approximate': False}]}])
        self.write_session_fixture('20261021-195755-416285', '2026-10-21 19:57', '05:00',
            [{'id': 1, 't': '00:05', 'text': '无录音句子'}])
        _, merged = self.request('/api/v1/sessions/merge',
                                 {'files': ['20261021-195755-416285', ts_a]}, key='merge-audio')
        name = merged['file']
        _, response = self.request('/api/v1/session?file=' + name)
        session = response['session']
        # 合并课堂自身没有录音：顶层 recordings 为空，近似 span 合成分支不适用。
        self.assertEqual(session['recordings'], [])
        span = session['lines'][0]['audio'][0]
        self.assertEqual(span['source_session'], ts_a)
        self.assertIn('recording=lecture-%s-part001.wav' % ts_a, span['url'])
        self.assertIn('file=' + name, span['url'])
        # 来源录音仍在时，逐行回放可用。
        code, audio = self.request('/api/v1/audio?recording=lecture-%s-part001.wav&file=%s' % (ts_a, name))
        self.assertEqual(code, 200)
        self.assertEqual(audio, 'RIFF-fixture')
        # 来源录音被删后：span 无 url、音频 404，但合并会话仍可正常阅读。
        (recordings / ('lecture-%s-part001.wav' % ts_a)).unlink()
        _, after = self.request('/api/v1/session?file=' + name)
        span_after = after['session']['lines'][0]['audio'][0]
        self.assertNotIn('url', span_after)
        code, body = self.request('/api/v1/audio?recording=lecture-%s-part001.wav&file=%s' % (ts_a, name))
        self.assertEqual(code, 404)
        self.assertEqual(body['error']['code'], 'audio_not_found')

    def test_repeated_merge_keeps_innermost_source_and_audio(self):
        # 嵌套合并（合并产物再被合并）：行 source 与 span source_session 必须
        # 保留最内层来源课堂 A，录音回放不得指向中间合并 stem（否则 url 消失）。
        ts_a = '20261021-193609-987133'
        ts_b = '20261021-195755-416285'
        ts_c = '20261022-080000-000000'
        recordings = self.root / 'recordings'
        recordings.mkdir(parents=True)
        (recordings / ('lecture-%s-part001.wav' % ts_a)).write_bytes(b'RIFF-fixture')
        self.write_session_fixture(ts_a, '2026-10-21 19:36', '10:00',
            [{'id': 1, 't': '00:10', 'text': 'A第一句',
              'audio': [{'file': 'lecture-%s-part001.wav' % ts_a, 'start': 0.0,
                         'end': 1.0, 'approximate': False}]}])
        self.write_session_fixture(ts_b, '2026-10-21 19:57', '05:00',
            [{'id': 1, 't': '00:05', 'text': 'B第一句'}])
        self.write_session_fixture(ts_c, '2026-10-22 08:00', '01:00',
            [{'id': 1, 't': '00:05', 'text': 'C第一句'}])
        _, first = self.request('/api/v1/sessions/merge', {'files': [ts_a, ts_b]},
                                key='merge-nested-1')
        merged1 = first['file']
        self.assertTrue((self.root / 'sessions' / (merged1 + '.json')).is_file())
        _, second = self.request('/api/v1/sessions/merge', {'files': [merged1, ts_c]},
                                 key='merge-nested-2')
        merged2 = second['file']
        _, response = self.request('/api/v1/session?file=' + merged2)
        session = response['session']
        # merged_from 仍记录直接来源，按 started_at 排序（C 早于现在生成的 merged1）。
        self.assertEqual(session['merged_from'], [ts_c, merged1])
        # C 行来源指向真实课堂 C；A 行跨两层嵌套仍保留最内层来源与回放。
        self.assertEqual(session['lines'][0]['source'], ts_c)
        line_a = session['lines'][1]
        self.assertEqual(line_a['source'], ts_a)          # 不是 merged1
        span = line_a['audio'][0]
        self.assertEqual(span['source_session'], ts_a)
        self.assertIn('recording=lecture-%s-part001.wav' % ts_a, span['url'])
        self.assertIn('file=' + merged2, span['url'])
        self.assertEqual(session['lines'][2]['source'], ts_b)
        code, audio = self.request('/api/v1/audio?recording=lecture-%s-part001.wav&file=%s'
                                   % (ts_a, merged2))
        self.assertEqual(code, 200)
        self.assertEqual(audio, 'RIFF-fixture')

    def test_merge_rejects_in_progress_current_session(self):
        # 正在录制的当前课堂不得混入合并：其快照会永远落后于实时状态。
        self.start_demo()
        current = self.c.SESSION_TS
        self.write_session_fixture('20261021-193609-987133', '2026-10-21 19:36', '10:00',
                                   [{'id': 1, 't': '00:10', 'text': '历史课'}])
        before = sorted(p.name for p in (self.root / 'sessions').glob('*.json'))
        code, body = self.request('/api/v1/sessions/merge',
                                  {'files': [current, '20261021-193609-987133']},
                                  key='merge-live')
        self.assertEqual(code, 409)
        self.assertEqual(body['error']['code'], 'lesson_not_finished')
        self.assertIn('尚未结束', body['error']['message'])
        # 拦截后不落任何产物（无新 json、无 .tmp 残留）。
        self.assertEqual(sorted(p.name for p in (self.root / 'sessions').glob('*.json')), before)
        self.assertEqual(list((self.root / 'sessions').glob('*.tmp')), [])
        # 不含当前课堂的历史合并不受守卫影响。
        self.write_session_fixture('20261022-080000-000000', '2026-10-22 08:00', '01:00',
                                   [{'id': 1, 't': '00:05', 'text': '另一节'}])
        code, body = self.request('/api/v1/sessions/merge',
                                  {'files': ['20261021-193609-987133', '20261022-080000-000000']},
                                  key='merge-live-2')
        self.assertEqual(code, 200)

    def test_merge_allows_stale_running_history_session(self):
        # 崩溃遗留的陈旧 running 历史会话（stem ≠ 当前 session_ts）仍可合并：
        # 系统没有任何 API 能把历史会话转为 stopped，一并拦截将使其永远无法合并。
        self.write_session_fixture('20261021-193609-987133', '2026-10-21 19:36', '10:00',
                                   [{'id': 1, 't': '00:10', 'text': '崩溃遗留'}],
                                   status='running')
        self.write_session_fixture('20261021-195755-416285', '2026-10-21 19:57', '05:00',
                                   [{'id': 1, 't': '00:05', 'text': '正常历史课'}])
        code, body = self.request('/api/v1/sessions/merge',
                                  {'files': ['20261021-193609-987133', '20261021-195755-416285']},
                                  key='merge-stale')
        self.assertEqual(code, 200)
        _, response = self.request('/api/v1/session?file=' + body['file'])
        self.assertEqual(len(response['session']['lines']), 2)

    def test_merge_allows_current_session_after_finish(self):
        # 当前课堂 finish（status → stopped）之后，其文件可照常参与合并。
        self.start_demo()
        current = self.c.SESSION_TS
        self.write_session_fixture('20261021-195755-416285', '2026-10-21 19:57', '05:00',
                                   [{'id': 1, 't': '00:05', 'text': '历史课'}])
        _, result = self.request('/api/v1/finish', {'summarize': False})
        self.assertEqual(self.job(result['job_id'])['status'], 'done')
        code, body = self.request('/api/v1/sessions/merge',
                                  {'files': [current, '20261021-195755-416285']},
                                  key='merge-finished')
        self.assertEqual(code, 200)
        _, response = self.request('/api/v1/session?file=' + body['file'])
        session = response['session']
        # 按 started_at 排序：10-21 的历史课在前，刚结束的当前课在后。
        self.assertEqual(session['merged_from'], ['20261021-195755-416285', current])

    def test_merge_dedupes_cross_session_term_variants(self):
        # 跨会话术语归一化键必须与课堂内 add_card 一致（[\s-]+ 去空白与连字符）：
        # 'machine learning' 与 'machine-learning' 去重为一张卡。
        self.write_session_fixture('20261021-193609-987133', '2026-10-21 19:36', '10:00',
            [{'id': 1, 't': '00:10', 'text': '讲 machine learning'}],
            cards=[{'id': 1, 'term': 'machine learning', 'cat': '基础', 'ex': '首次解释', 'why': '',
                    'src': 'glossary', 't': '00:10', 'created_at': '00:10', 'line_id': 1,
                    'occurrences': [{'line_id': 1, 't': '00:10'}], 'context': ''}])
        self.write_session_fixture('20261021-195755-416285', '2026-10-21 19:57', '05:00',
            [{'id': 1, 't': '00:05', 'text': '复习 machine-learning'}],
            cards=[{'id': 1, 'term': 'machine-learning', 'cat': '基础', 'ex': '后来又解释', 'why': '',
                    'src': 'glossary', 't': '00:05', 'created_at': '00:05', 'line_id': 1,
                    'occurrences': [{'line_id': 1, 't': '00:05'}], 'context': ''}])
        code, body = self.request('/api/v1/sessions/merge',
                                  {'files': ['20261021-193609-987133', '20261021-195755-416285']},
                                  key='merge-term')
        self.assertEqual(code, 200)
        _, response = self.request('/api/v1/session?file=' + body['file'])
        cards = response['session']['cards']
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]['term'], 'machine learning')  # 保留首见会话字段
        self.assertEqual(cards[0]['occurrences'],
                         [{'line_id': 1, 't': '00:10'}, {'line_id': 2, 't': '10:05'}])

    def test_legacy_web_and_api_remain_available(self):
        self.assertEqual(self.request('/')[0], 200)
        code, state = self.request('/state')
        self.assertEqual(code, 200)
        self.assertIn('lines', state)
        self.assertEqual(self.request('/start', {})[0], 200)
        self.assertTrue(self.c.SESSION['started'])


class ProcessTests(unittest.TestCase):
    def run_process(self, signal_shutdown=False, demo=True):
        with tempfile.TemporaryDirectory() as directory:
            command = [sys.executable, '-u', str(ROOT/'native_backend.py'), '--data-dir', directory]
            command += ['--demo'] if demo else ['--no-llm']
            proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                import selectors
                with selectors.DefaultSelector() as selector:
                    selector.register(proc.stdout, selectors.EVENT_READ)
                    self.assertTrue(selector.select(5), 'backend did not announce readiness')
                ready = json.loads(proc.stdout.readline())
                self.assertEqual(ready['event'], 'ready')
                base = ready['base_url']
                with urlopen(base+'/api/v1/status') as response:
                    self.assertFalse(json.load(response)['state']['started'])
                if signal_shutdown:
                    proc.send_signal(signal.SIGTERM)
                else:
                    req = Request(base+'/api/v1/shutdown', data=b'{}', headers={'Content-Type':'application/json'})
                    with urlopen(req) as response:
                        self.assertIn('job_id', json.load(response))
                stdout, stderr = proc.communicate(timeout=8)
                self.assertEqual(proc.returncode, 0, stderr)
                self.assertTrue(json.loads(stdout.strip())['safe_to_exit'])
                self.assertFalse((Path(directory)/'recordings').exists())
                self.assertFalse((Path(directory)/'sessions').exists())
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.communicate()

    def test_process_ready_and_graceful_shutdown(self):
        self.run_process()

    def test_sigterm_uses_graceful_shutdown(self):
        self.run_process(signal_shutdown=True)

    def test_real_mode_waits_without_loading_model_or_opening_mic(self):
        self.run_process(demo=False)


if __name__ == '__main__':
    unittest.main()
