import json
import concurrent.futures
import re
import threading
import unittest
from unittest.mock import patch

import reporting
import test_native_backend as fixtures


def fake_map(llm, messages, **kwargs):
    if '仅返回JSON' not in messages[0]['content']:
        return '本讲依次介绍全部主题。'
    text = messages[-1]['content']
    timestamps = re.findall(r'^\[([^]]+)\]', text, re.M)
    return json.dumps({'overview': '本段概览', 'topics': [
        {'title': '主题'+t, 't': t, 'body': '原文讲解：'+text} for t in dict.fromkeys(timestamps)],
        'terms': [{'term': '术语'+timestamps[-1], 'definition': '来自本段'}]}, ensure_ascii=False)


class ReportGenerationTests(unittest.TestCase):
    def test_full_long_source_tail_notes_and_doubts_survive(self):
        snap = {'lines': [{'id': i+1, 't': '%02d:00'%i, 'text': '知识点%d'%i+'甲'*700} for i in range(90)],
                'notes': [{'line_id': 90, 'text': '我的末尾笔记'}],
                'reviews': [{'t': '89:00', 'title': '最后疑问'}]}
        result = reporting.generate({}, snap, fake_map)
        for i in range(90):
            self.assertIn('知识点%d'%i, result)
        self.assertIn('我的末尾笔记', result)
        self.assertIn('最后疑问', result)
        for section in ('本讲概览', '知识点', '术语表', '值得回看的位置'):
            self.assertIn('## '+section, result)

    def test_oversized_single_line_is_split_without_losing_text_or_time(self):
        text = ''.join(str(i)+'字' for i in range(5000))
        chunks = list(reporting.source_chunks({'lines':[{'t':'88:12','text':text}]}))
        self.assertGreater(len(chunks),1)
        self.assertEqual(''.join(c.split('转写：',1)[1].rstrip('\n') for c,_ in chunks),text)
        self.assertTrue(all('88:12' in ts and len(c)<=5500 for c,ts in chunks))

    def test_malformed_or_unattributed_generation_fails(self):
        snap={'lines':[{'t':'00:01','text':'知识点'}]}
        for response in ['{}', '{"topics":', json.dumps({'overview':'概览','topics':[{'title':'虚构','body':'讲解','t':'99:99'}],'terms':[]})]:
            with self.assertRaises(ValueError):
                reporting.generate({},snap,lambda *a:response)

    def test_review_dialogue_messages_never_enter_source_chunks(self):
        dialogue = [{'role': r, 'content': '多轮对话原文' * 1600}
                    for r in ('user', 'assistant', 'user', 'assistant', 'user', 'assistant')]
        review = {'t': '01:00', 'title': '带对话的疑问', 'context': '当前原句',
                  'background': '课堂前文', 'explanation': '卡片解释',
                  'messages': dialogue, 'done': True}
        chunks = list(reporting.source_chunks({'lines': [{'id': 1, 't': '00:12', 'text': '课堂正文'}],
                                               'reviews': [review]}))
        joined = '\n'.join(c for c, _ in chunks)
        # 瘦身后一条带多轮对话的疑问不再独占多个 5500 字符块，messages 内容不进源材料。
        self.assertEqual(len(chunks), 1)
        self.assertNotIn('"role"', joined)
        self.assertNotIn('多轮对话原文', joined)
        for keep in ('带对话的疑问', '当前原句', '课堂前文', '卡片解释'):
            self.assertIn(keep, joined)

    def test_topics_sort_by_timestamp_and_highlights_cap_at_five(self):
        # 转写行 00:00..11:00 按分钟整点排布；笔记显式带 00:30 的时间戳，但 rows
        # 顺序在全部转写行之后（会进入后面的分段）。未标时的笔记排尾。
        lines = [{'id': i + 1, 't': '%02d:00' % i, 'text': '知识点%d' % i + '甲' * 700}
                 for i in range(12)]
        snap = {'lines': lines,
                'notes': [{'t': '00:30', 'text': '早于后续转写的笔记知识点'},
                          {'text': '没有时间戳的笔记'}]}
        result = reporting.generate({}, snap, fake_map)
        stamps = re.findall(r'### \d+\. 主题(\d{2,3}:\d{2}|未标时)', result)
        self.assertIn('00:30', stamps)
        # 时间戳全局稳定排序：00:30 的笔记知识点必须排在 01:00 的转写知识点之前。
        self.assertEqual(stamps.index('00:30'), 1)
        self.assertEqual(stamps, sorted(stamps, key=reporting.topic_seconds),
                         '知识点标题必须按时间戳升序')
        self.assertEqual(stamps[-1], '未标时', '未标时的知识点排尾')
        # “值得回看的位置”只取排序后的前 5 条，且首条是最早的知识点。
        tail = result.split('## 值得回看的位置', 1)[1]
        bullets = [line for line in tail.splitlines() if line.startswith('- ')]
        self.assertLessEqual(len(bullets), 5)
        self.assertIn('00:00', bullets[0])

    def test_progress_reports_initial_and_every_piece(self):
        snap = {'lines': [{'id': i + 1, 't': '%02d:00' % i, 'text': '知识点%d' % i + '甲' * 3000}
                          for i in range(4)]}
        total = len(list(reporting.source_chunks(snap)))
        events = []
        result = reporting.generate({}, snap, fake_map,
                                    on_progress=lambda done, total_: events.append((done, total_)))
        self.assertTrue(result)
        self.assertEqual(events[0], (0, total), '受理后先报 (0, total)')
        # 三个线程并发完成，回调顺序不保证，但 done 必须恰好各出现一次且以 total 收尾。
        self.assertEqual(sorted(done for done, _ in events[1:]), list(range(1, total + 1)))
        self.assertEqual(events[-1], (total, total))
        self.assertTrue(all(t == total for _, t in events))


class ReportResumeTests(unittest.TestCase):
    @staticmethod
    def flaky_map(fixed):
        calls = []
        def call(llm, messages, **kwargs):
            if '仅返回JSON' not in messages[0]['content']:
                return '本讲依次介绍全部主题。'
            text = messages[-1]['content']
            calls.append(text[:20])
            stamps = re.findall(r'^\[([^]]+)\]', text, re.M)
            if '知识点5' in text and not fixed['on']:
                return 'not-json'
            return json.dumps({'overview': '本段概览', 'topics': [
                {'title': '主题' + t, 't': t, 'body': '原文讲解：' + text[:40]} for t in dict.fromkeys(stamps)],
                'terms': [{'term': '术语' + stamps[-1], 'definition': '来自本段'}]}, ensure_ascii=False)
        return call, calls

    def test_retry_reuses_successful_pieces_only(self):
        snap = {'lines': [{'id': i + 1, 't': '%02d:00' % i, 'text': '知识点%d' % i + '甲' * 3000}
                          for i in range(6)]}
        fixed = {'on': False}
        call, calls = self.flaky_map(fixed)
        cache = {}
        with self.assertRaises(ValueError):
            reporting.generate({}, snap, call, cache=cache)
        # 5 个好段各 1 次调用，坏段烧完 3 次尝试；只有成功段入缓存。
        self.assertEqual(len(calls), 8)
        self.assertEqual(len(cache), 5)
        fixed['on'] = True
        calls.clear()
        result = reporting.generate({}, snap, call, cache=cache)
        # 重试只重算修复后的坏段，已成功段不再调用模型。
        self.assertEqual(len(calls), 1)
        self.assertIn('主题05:00', result)

    def test_changed_source_invalidates_cached_piece(self):
        snap = {'lines': [{'id': 1, 't': '00:12', 'text': '旧正文'}]}
        cache = {}
        reporting.generate({}, snap, fake_map, cache=cache)
        self.assertEqual(len(cache), 1)
        snap['lines'][0]['text'] = '新正文'
        calls = []
        def counting(llm, messages, **kwargs):
            if '仅返回JSON' not in messages[0]['content']:
                return '本讲概览。'
            calls.append(1)
            return fake_map(llm, messages, **kwargs)
        reporting.generate({}, snap, counting, cache=cache)
        # 块内容指纹不符 → 该段自动失效并重算。
        self.assertEqual(len(calls), 1)


class ReportAPITests(unittest.TestCase):
    setUp = fixtures.NativeBackendTests.setUp
    tearDown = fixtures.NativeBackendTests.tearDown
    request = fixtures.NativeBackendTests.request
    job = fixtures.NativeBackendTests.job
    def prepare(self):
        self.c.STATE.update(lines=[{'id':1,'t':'00:12','text':'完整课堂末尾','line_revision':0}])
        self.c.llm_post=fake_map

    def archive(self, name='20000101-000000', report=None):
        folder = self.root / 'sessions'
        folder.mkdir(exist_ok=True)
        path = folder / (name + '.json')
        snap = {'session_id': name, 'lines': [{'id': 1, 't': '00:12', 'text': '历史课堂全文'}],
                'notes': [{'line_id': 1, 'text': '历史人工笔记'}],
                'reviews': [{'t': '00:12', 'title': '历史疑问'}],
                'recordings': [{'file': 'keep.wav'}], 'unknown_metadata': {'preserve': True}}
        if report is not None:
            snap['report'] = report
        path.write_text(json.dumps(snap), encoding='utf-8')
        return path, snap

    def test_archive_lifecycle_preserves_source_and_live_state(self):
        path, source = self.archive()
        live = self.c.STATE.snapshot()
        entered, gate = threading.Event(), threading.Event()
        def generate(llm, snap, call, cache=None, on_progress=None):
            self.assertEqual(snap, source)
            entered.set()
            self.assertTrue(gate.wait(3))
            return '历史报告正文'
        with patch.object(self.c.reporting, 'generate', side_effect=generate) as model:
            try:
                code, accepted = self.request('/api/v1/report', {'file': path.stem})
                self.assertEqual(code, 200)
                self.assertTrue(entered.wait(1))
                running = json.loads(path.read_text())['report']
                self.assertEqual(running['status'], 'running')
                self.assertEqual(self.request('/api/v1/report?file=' + path.stem)[1]['report'], running)
                with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
                    duplicates = list(pool.map(lambda _: self.request('/api/v1/report',
                        {'file': path.stem, 'regenerate': True}), range(6)))
                self.assertTrue(all(code == 200 and r['job_id'] == accepted['job_id'] for code, r in duplicates))
            finally:
                gate.set()
            done = self.job(accepted['job_id'])
            self.assertEqual(done['status'], 'done')
            report = done['result']['report']
            self.assertEqual(report['markdown'], '历史报告正文')
            self.assertEqual(report['status'], 'done')
            self.assertTrue(report['generated_at'])
            self.assertEqual(report['model'], 'demo')
            saved = json.loads(path.read_text())
            self.assertEqual(saved.pop('report'), report)
            self.assertEqual(saved, source)
            self.assertEqual(self.request('/api/v1/report?file=' + path.stem)[1]['report'], report)
            _, cached = self.request('/api/v1/report', {'file': path.stem})
            self.assertEqual(self.job(cached['job_id'])['result']['report'], report)
            self.assertEqual(model.call_count, 1)
        self.assertEqual(self.c.STATE.snapshot(), live)
        self.assertFalse(path.with_suffix('.tmp').exists())

    def test_archive_failure_retry_history_and_stale_running(self):
        old = dict(reporting.empty_report(), markdown='旧正文', status='done', model='old', generated_at='yesterday')
        path, source = self.archive(report=old)
        with patch.object(self.c.reporting, 'generate', side_effect=RuntimeError('模拟网络失败')):
            _, accepted = self.request('/api/v1/report', {'file': path.stem, 'regenerate': True})
            self.assertEqual(self.job(accepted['job_id'])['status'], 'error')
        failed = json.loads(path.read_text())
        self.assertEqual(failed['report'], dict(old, status='error', error='模拟网络失败'))
        self.assertNotIn('report_history', failed)
        self.c.llm_post = fake_map
        _, accepted = self.request('/api/v1/report', {'file': path.stem, 'regenerate': True})
        self.assertEqual(self.job(accepted['job_id'])['status'], 'done')
        saved = json.loads(path.read_text())
        self.assertEqual(saved.pop('report_history'), [old])
        report = saved.pop('report')
        for text in ('历史课堂全文', '历史人工笔记', '历史疑问'):
            self.assertIn(text, report['markdown'])
        source.pop('report')
        self.assertEqual(saved, source)
        path, _ = self.archive('20000102-000000', dict(old, status='running'))
        stale = self.request('/api/v1/report?file=' + path.stem)[1]['report']
        self.assertEqual(stale['status'], 'error')
        self.assertEqual(stale['markdown'], old['markdown'])

    def test_archive_and_current_jobs_run_independently(self):
        self.prepare()
        paths = [self.archive(name)[0] for name in ('20000101-000000', '20000102-000000')]
        entered = [threading.Event() for _ in range(3)]
        gate = threading.Event()
        jobs = []
        def generate(llm, snap, call, cache=None, on_progress=None):
            index = next((i for i, p in enumerate(paths) if p.stem == snap['session_id']), 2)
            entered[index].set()
            if not gate.wait(3):
                raise RuntimeError('parallel generation did not start')
            return 'report ' + str(index)
        with patch.object(self.c.reporting, 'generate', side_effect=generate):
            try:
                for body in [{'file': p.stem} for p in paths] + [{}]:
                    code, result = self.request('/api/v1/report', body)
                    self.assertEqual(code, 200)
                    jobs.append(result['job_id'])
                self.assertEqual(len(set(jobs)), 3)
                self.assertTrue(all(event.wait(1) for event in entered))
                self.assertEqual(self.request('/api/v1/report', {})[1]['job_id'], jobs[2])
            finally:
                gate.set()
            self.assertTrue(all(self.job(j)['status'] == 'done' for j in jobs))

    def test_archive_file_validation_and_capability(self):
        self.assertIs(self.request('/api/v1/settings')[1]['report_archive'], True)
        code, result = self.request('/api/v1/report', {'file': '19990101-000000'})
        self.assertEqual(code, 404)
        self.assertEqual(result['error']['code'], 'session_not_found')
        for name in ('../config', 'abc', '', 123, None, [], '20000101-000000.json'):
            self.assertEqual(self.request('/api/v1/report', {'file': name})[0], 400)
        self.assertEqual(self.c.JOBS, {})

    def test_report_lifecycle_delta_history_retry_and_validation(self):
        self.prepare()
        self.assertEqual(self.request('/api/v1/report')[1]['report']['status'],'idle')
        self.assertEqual(self.request('/api/v1/report',{'regenerate':'yes'})[0],400)
        gate=threading.Event();entered=threading.Event()
        def slow(*args,**kwargs):
            entered.set();gate.wait(2);return fake_map(*args,**kwargs)
        self.c.llm_post=slow
        _,a=self.request('/api/v1/report',{})
        self.assertTrue(entered.wait(1))
        _,b=self.request('/api/v1/report',{'regenerate':True})
        self.assertEqual(a['job_id'],b['job_id'])
        self.assertEqual(self.request('/api/v1/report')[1]['report']['status'],'running')
        gate.set();self.assertEqual(self.job(a['job_id'])['status'],'done')
        report=self.request('/api/v1/report')[1]['report']
        self.assertIn('完整课堂末尾',report['markdown'])
        with patch.object(self.c.reporting, 'generate', side_effect=AssertionError('cached report called model')):
            _, cached = self.request('/api/v1/report', {})
            self.assertEqual(self.job(cached['job_id'])['result']['report'], report)
        delta=self.request('/api/v1/state')[1]
        self.assertEqual(delta['report'],report)
        unchanged=self.request('/api/v1/state?session_id=%s&revision=%s'%(delta['session_id'],delta['revision']))[1]
        self.assertIsNone(unchanged['report'])
        saved=self.request('/api/v1/report?file='+self.c.SESSION_TS)[1]
        self.assertEqual(saved['report'],report)
        self.c.llm_post=lambda *a: (_ for _ in ()).throw(RuntimeError('网络错误'))
        _,r=self.request('/api/v1/report',{'regenerate':True})
        self.assertEqual(self.job(r['job_id'])['status'],'error')
        failed=self.request('/api/v1/report')[1]['report']
        self.assertEqual(failed['markdown'],report['markdown'])
        self.assertEqual(failed['status'],'error')
        self.c.llm_post=fake_map
        _,r=self.request('/api/v1/report',{'regenerate':True})
        self.assertEqual(self.job(r['job_id'])['status'],'done')
        self.assertEqual(len(self.c.STATE.snapshot()['report_history']),1)
        self.assertNotEqual(self.request('/api/v1/report?file=../../config')[0],200)

    def test_finish_triggers_report_and_old_archives_are_idle(self):
        self.prepare();self.c.SESSION['started']=True
        _,r=self.request('/api/v1/finish',{})
        self.assertEqual(self.job(r['job_id'])['status'],'done')
        with self.c.JOBS_LOCK:
            finalizers=[k for k,v in self.c.JOBS.items() if v['kind']=='report-finalize']
        for jid in finalizers:
            self.assertEqual(self.job(jid)['status'], 'done')
        with self.c.JOBS_LOCK:
            jobs=[k for k,v in self.c.JOBS.items() if v['kind']=='report']
        self.assertEqual(len(jobs),1)
        self.assertEqual(self.job(jobs[0])['status'],'done')
        p=self.root/'sessions'/'20000101-000000.json'
        p.write_text(json.dumps({'lines':[], 'session_id':'old'}))
        self.assertEqual(self.request('/api/v1/report?file='+p.stem)[1]['report']['status'],'idle')

    def test_finish_refreshes_an_earlier_report_with_flushed_tail(self):
        self.prepare();self.c.SESSION['started']=True
        _,job=self.request('/api/v1/report',{})
        self.assertEqual(self.job(job['job_id'])['status'],'done')
        with self.c.STATE.lock:
            self.c.STATE.d['lines'].append({'id':2,'t':'49:00','text':'最后一分钟新知识','line_revision':0})
        _,finish=self.request('/api/v1/finish',{})
        self.assertEqual(self.job(finish['job_id'])['status'],'done')
        with self.c.JOBS_LOCK:
            finalizer=next(k for k,v in self.c.JOBS.items() if v['kind']=='report-finalize')
        latest=self.job(finalizer)['result']
        self.assertEqual(self.job(latest)['status'],'done')
        self.assertIn('最后一分钟新知识',self.request('/api/v1/report')[1]['report']['markdown'])

    def test_no_transcript_and_no_cloud_policy(self):
        self.assertEqual(self.request('/api/v1/report',{})[0],400)
        self.prepare();self.runtime.args.no_llm=True
        self.assertEqual(self.request('/api/v1/report',{})[0],409)

    def test_demo_runtime_returns_deterministic_report(self):
        # 不替换 llm_post：走 runtime 自带的确定性演示应答，报告链路在无密钥通道可演示。
        self.c.STATE.update(lines=[{'id': 1, 't': '00:12', 'text': '演示课堂第一段', 'line_revision': 0},
                                   {'id': 2, 't': '00:40', 'text': '演示课堂第二段', 'line_revision': 0}])
        _, accepted = self.request('/api/v1/report', {})
        done = self.job(accepted['job_id'])
        self.assertEqual(done['status'], 'done')
        report = done['result']['report']
        self.assertEqual(report['model'], 'demo')
        for marker in ('演示', '00:12', '00:40', '本讲概览', '知识点', '术语表', '值得回看的位置'):
            self.assertIn(marker, report['markdown'])
        # 演示应答对非报告提示保持原固定文案，不得抛异常（签名同 llm_post：llm 在前）。
        self.assertIn('演示回答', self.c.llm_post({'model': 'demo'}, [{'role': 'system', 'content': '复习解释'},
                                                   {'role': 'user', 'content': '举个例子'}]))
        # 成功后按目标清空段级缓存（companion 接线）。
        self.assertNotIn('report', self.c._REPORT_PIECE_CACHE)

    def test_report_piece_cache_lifecycle_at_api_level(self):
        self.prepare()
        self.c.llm_post = lambda *a, **k: (_ for _ in ()).throw(RuntimeError('网络错误'))
        _, accepted = self.request('/api/v1/report', {})
        self.assertEqual(self.job(accepted['job_id'])['status'], 'error')
        self.assertIn('report', self.c._REPORT_PIECE_CACHE)  # 失败保留缓存供重试
        self.c.llm_post = fake_map
        _, accepted = self.request('/api/v1/report', {'regenerate': True})
        self.assertEqual(self.job(accepted['job_id'])['status'], 'done')
        self.assertNotIn('report', self.c._REPORT_PIECE_CACHE)  # 成功清空

    def test_report_cache_evicts_oldest_target_when_over_limit(self):
        # 失败未重试的归档目标按设计保留缓存常驻内存；目标数超过上限时按插入序
        # 淘汰最旧键，缓存键数有界（淘汰只损失缓存优化，generate 会重建重算）。
        limit = self.c._REPORT_PIECE_CACHE_MAX_KEYS
        self.c.llm_post = lambda *a, **k: (_ for _ in ()).throw(RuntimeError('网络错误'))
        for index in range(limit + 1):
            name = '200001%02d-000000' % (index + 1)
            self.archive(name)
            _, accepted = self.request('/api/v1/report', {'file': name})
            self.assertEqual(self.job(accepted['job_id'])['status'], 'error')
        self.assertEqual(len(self.c._REPORT_PIECE_CACHE), limit)
        self.assertNotIn('report:20000101-000000', self.c._REPORT_PIECE_CACHE)
        self.assertIn('report:200001%02d-000000' % (limit + 1), self.c._REPORT_PIECE_CACHE)

    def test_shutdown_clears_piece_cache(self):
        # _shutdown 成功路径在 exit_ready 前清空缓存，进程退出前释放常驻内存。
        self.prepare()
        self.c.llm_post = lambda *a, **k: (_ for _ in ()).throw(RuntimeError('网络错误'))
        _, accepted = self.request('/api/v1/report', {})
        self.assertEqual(self.job(accepted['job_id'])['status'], 'error')
        self.assertIn('report', self.c._REPORT_PIECE_CACHE)
        _, response = self.request('/api/v1/shutdown', {'summarize': False})
        self.assertEqual(self.job(response['job_id'])['status'], 'done')
        self.assertTrue(self.runtime.exit_ready.is_set())
        self.assertEqual(self.c._REPORT_PIECE_CACHE, {})

    def test_job_progress_visible_while_running_and_cleared_after(self):
        # 进度经 on_progress 写进 JOBS[job_id]['progress']（JOBS_LOCK 内），
        # /api/v1/jobs 轮询端原样带出；任务结束后不再有 running 语义的进度残留。
        self.prepare()
        first_call, gate = threading.Event(), threading.Event()
        def slow(llm, messages, **kwargs):
            if '仅返回JSON' not in messages[0]['content']:
                return '本讲概览。'
            if not first_call.is_set():
                first_call.set()
                gate.wait(2)
            return fake_map(llm, messages, **kwargs)
        self.c.llm_post = slow
        _, accepted = self.request('/api/v1/report', {})
        self.assertTrue(first_call.wait(1))
        # self.job() 会等到任务非 running，取瞬时进度必须直接轮询 /jobs。
        _, job = self.request('/api/v1/jobs?id=' + accepted['job_id'])
        self.assertEqual(job['status'], 'running')
        self.assertIsInstance(job['progress'], dict)
        self.assertGreaterEqual(job['progress']['total'], 1)
        self.assertLessEqual(job['progress']['done'], job['progress']['total'])
        gate.set()
        self.assertEqual(self.job(accepted['job_id'])['status'], 'done')

