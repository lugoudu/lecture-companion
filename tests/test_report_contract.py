"""LC-004: report target contracts through the real HTTP handlers, without sockets.

Only the response transport is replaced. Parsing, dispatch, jobs and persistence
are production code; every engine uses --demo and a fresh temporary data root.
"""
import copy
from email.message import Message
import io
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_native_backend as fixtures
import test_report as reports


class ReportContractTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='lc004-report-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.c = fixtures.fresh_engine()
        self.runtime = fixtures.native.BackendRuntime(
            fixtures.native.options(['--demo', '--data-dir', str(self.root)]), self.c)
        self.handler = fixtures.native.handler_class(self.runtime)
        self.prepare()

    prepare = reports.ReportAPITests.prepare
    job = fixtures.NativeBackendTests.job

    def request(self, path, body=None):
        handler = self.handler.__new__(self.handler)
        handler.path = path
        handler.server = SimpleNamespace(server_port=8760)
        handler.headers = Message()
        handler.headers['Host'] = '127.0.0.1:8760'
        raw = b'' if body is None else json.dumps(body).encode('utf-8')
        handler.headers['Content-Length'] = str(len(raw))
        handler.headers['Content-Type'] = 'application/json'
        handler.rfile = io.BytesIO(raw)
        responses = []
        # Serialize and deserialize just as the wire would, avoiding shared refs.
        handler.json = lambda value, code=200: responses.append(
            (code, json.loads(json.dumps(value))))
        (handler.do_GET if body is None else handler.do_POST)()
        self.assertEqual(len(responses), 1)
        return responses[0]

    def archive(self, name='20000101-000000', old=True):
        folder = self.root / 'sessions'
        folder.mkdir(exist_ok=True)
        source = {
            'session_id': name,
            'lines': [{'id': 17, 't': '09:12', 'text': '历史全文\n 空格\tΩ',
                       'unknown': {'nested': [None, False, 1.25]}}],
            'notes': [{'line_id': 17, 'text': '手写笔记\n第二行'}],
            'reviews': [{'t': '09:12', 'title': '疑问', 'messages': []}],
            'unknown_metadata': {'unicode': '保留é', 'zero': 0, 'empty': [],
                                 'nested': {'key': '  原样  '}},
            'recordings': [{'file': 'fixture-only.wav'}],
        }
        if old:
            source['report'] = dict(self.c.reporting.empty_report(),
                markdown='旧正文\n不可丢失', status='done', model='old', generated_at='yesterday')
            source['report_history'] = [dict(source['report'], markdown='更早正文')]
        path = folder / (name + '.json')
        path.write_text(json.dumps(source, ensure_ascii=False, indent=2), encoding='utf-8')
        return path, source

    def read(self, path):
        return json.loads(path.read_text(encoding='utf-8'))

    def source_bytes(self, snapshot):
        """Canonical UTF-8 compares all non-report JSON values, not formatting."""
        return json.dumps({k: v for k, v in snapshot.items()
                           if k not in ('report', 'report_history')},
                          ensure_ascii=False, sort_keys=True).encode('utf-8')

    def test_live_post_only_changes_current_target(self):
        path, _ = self.archive()
        before = path.read_bytes()
        with patch.object(self.c.reporting, 'generate', return_value='live only'):
            code, accepted = self.request('/api/v1/report', {})
            self.assertEqual(code, 200)
            done = self.job(accepted['job_id'])
        self.assertEqual(done['status'], 'done')
        self.assertEqual(self.c.STATE.snapshot()['report']['markdown'], 'live only')
        saved = self.read(path.parent / (self.c.SESSION_TS + '.json'))
        self.assertEqual(saved['report'], done['result']['report'])
        self.assertEqual(path.read_bytes(), before)

    def test_archive_success_preserves_all_source_fields_and_live_state(self):
        path, source = self.archive()
        other, _ = self.archive('20000102-000000')
        other_before = other.read_bytes()
        live = self.c.STATE.snapshot()
        with patch.object(self.c.reporting, 'generate', return_value='archive only') as model:
            code, accepted = self.request('/api/v1/report', {'file': path.stem, 'regenerate': True})
            self.assertEqual(code, 200)
            done = self.job(accepted['job_id'])
        self.assertEqual(done['status'], 'done')
        self.assertEqual(model.call_args.args[1], source)
        saved = self.read(path)
        self.assertEqual(saved['report'], done['result']['report'])
        self.assertEqual(saved['report']['markdown'], 'archive only')
        self.assertEqual(self.source_bytes(saved), self.source_bytes(source))
        self.assertEqual(saved['report_history'], source['report_history'] + [source['report']])
        self.assertEqual(self.c.STATE.snapshot(), live)
        self.assertEqual(other.read_bytes(), other_before)
        self.assertFalse((path.parent / (self.c.SESSION_TS + '.json')).exists())
        self.assertFalse(path.with_suffix('.tmp').exists())

    def test_parallel_targets_and_duplicate_posts_keep_jobs_and_results_isolated(self):
        # Exercise both completion orders with independent worker gates.
        for first in ('live', 'archive'):
            with self.subTest(first=first):
                path, source = self.archive()
                entered = {k: threading.Event() for k in ('live', 'archive')}
                release = {k: threading.Event() for k in entered}
                jobs = {}
                def generate(llm, snap, call, cache=None, on_progress=None):
                    target = 'archive' if snap['session_id'] == path.stem else 'live'
                    entered[target].set()
                    if not release[target].wait(5):
                        raise RuntimeError('test gate timed out')
                    return first + ':' + target
                with patch.object(self.c.reporting, 'generate', side_effect=generate) as model:
                    try:
                        for target, body in (('live', {'regenerate': True}),
                                             ('archive', {'file': path.stem, 'regenerate': True})):
                            code, accepted = self.request('/api/v1/report', body)
                            self.assertEqual(code, 200)
                            jobs[target] = accepted['job_id']
                            self.assertTrue(entered[target].wait(2))
                            code, duplicate = self.request('/api/v1/report', body)
                            self.assertEqual(code, 200)
                            self.assertEqual(duplicate['job_id'], jobs[target])
                            self.assertEqual(self.request('/api/v1/jobs?id=' + jobs[target])[1]['status'], 'running')
                        self.assertNotEqual(jobs['live'], jobs['archive'])
                        self.assertEqual(self.c.STATE.snapshot()['report']['status'], 'running')
                        self.assertEqual(self.read(path)['report']['status'], 'running')
                        second = 'archive' if first == 'live' else 'live'
                        release[first].set()
                        self.assertEqual(self.job(jobs[first])['status'], 'done')
                        pending = self.read(path)['report'] if second == 'archive' else self.c.STATE.snapshot()['report']
                        self.assertEqual(pending['status'], 'running')
                    finally:
                        for gate in release.values():
                            gate.set()
                        # Drain every accepted worker before patch/temp-dir cleanup.
                        results = {k: self.job(jid) for k, jid in jobs.items()}
                    self.assertEqual(model.call_count, 2)
                for target, result in results.items():
                    self.assertEqual(result['status'], 'done')
                    saved = self.read(path if target == 'archive' else path.parent / (self.c.SESSION_TS + '.json'))
                    self.assertEqual(saved['report'], result['result']['report'])
                    self.assertEqual(saved['report']['markdown'], first + ':' + target)
                self.assertEqual(self.c.STATE.snapshot()['report'], results['live']['result']['report'])
                self.assertEqual(self.source_bytes(self.read(path)), self.source_bytes(source))

    def test_archive_failure_preserves_old_body_and_does_not_append_history(self):
        for has_history in (False, True):
            with self.subTest(has_history=has_history):
                path, source = self.archive()
                if not has_history:
                    source.pop('report_history')
                    path.write_text(json.dumps(source), encoding='utf-8')
                live = self.c.STATE.snapshot()
                with patch.object(self.c.reporting, 'generate', side_effect=RuntimeError('mock failure')):
                    code, accepted = self.request('/api/v1/report', {'file': path.stem, 'regenerate': True})
                    self.assertEqual(code, 200)
                    self.assertEqual(self.job(accepted['job_id'])['status'], 'error')
                saved = self.read(path)
                self.assertEqual(saved['report'], dict(source['report'], status='error', error='mock failure'))
                self.assertEqual(self.source_bytes(saved), self.source_bytes(source))
                self.assertEqual(saved.get('report_history'), source.get('report_history'))
                self.assertEqual('report_history' in saved, has_history)
                self.assertEqual(self.c.STATE.snapshot(), live)

    def assert_rejected_without_writes(self, body, status, error=None):
        before = {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        live = self.c.STATE.snapshot()
        jobs = copy.deepcopy(self.c.JOBS)
        with patch.object(self.c.reporting, 'generate') as model:
            code, result = self.request('/api/v1/report', body)
            self.assertEqual(code, status)
            if error:
                self.assertEqual(result['error']['code'], error)
            model.assert_not_called()
        self.assertEqual(self.c.STATE.snapshot(), live)
        self.assertEqual(self.c.JOBS, jobs)
        self.assertEqual({p.relative_to(self.root): p.read_bytes() for p in self.root.rglob('*') if p.is_file()}, before)

    def test_invalid_file_returns_400_without_writes(self):
        path, _ = self.archive()
        for value in ('../config', '../../sessions/' + path.stem, path.stem + '.json',
                      None, 123, True, [], {}, ''):
            with self.subTest(file=value):
                self.assert_rejected_without_writes({'file': value}, 400)

    def test_missing_file_returns_404_session_not_found(self):
        self.assert_rejected_without_writes({'file': '19990101-000000'}, 404, 'session_not_found')

    def test_empty_archive_returns_400_without_dirtying_file(self):
        path, source = self.archive(old=False)
        source['lines'] = []
        path.write_text(json.dumps(source, indent=4), encoding='utf-8')
        self.assert_rejected_without_writes({'file': path.stem}, 400)

    def test_no_llm_returns_409_for_both_targets_without_writes(self):
        path, _ = self.archive()
        self.runtime.args.no_llm = True
        for body in ({}, {'file': path.stem, 'regenerate': True}):
            with self.subTest(body=body):
                self.assert_rejected_without_writes(body, 409, 'cloud_disabled')

    # Reuse the live assertions present before f474768, through this transport.
    def test_live_pre_f474768_lifecycle_delta_history_retry(self):
        reports.ReportAPITests.test_report_lifecycle_delta_history_retry_and_validation(self)

    def test_live_pre_f474768_finish_report(self):
        reports.ReportAPITests.test_finish_triggers_report_and_old_archives_are_idle(self)

    def test_live_pre_f474768_finish_refreshes_tail(self):
        reports.ReportAPITests.test_finish_refreshes_an_earlier_report_with_flushed_tail(self)


if __name__ == '__main__':
    unittest.main()
