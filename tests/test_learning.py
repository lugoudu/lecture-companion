import importlib.util
import json
import os
import struct
import sys
import tempfile
import threading
import time
import unittest
import wave
from pathlib import Path
from unittest.mock import patch, Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import learning


def fresh():
    spec = importlib.util.spec_from_file_location('test_companion', ROOT / 'companion.py')
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class LearningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = fresh()
        self.m.BASE = Path(self.tmp.name)
        self.m.NOTES_DIR = self.m.BASE / 'notes'
        self.m.REC_DIR = self.m.BASE / 'recordings'
        self.m.SAVE['flag'] = False
        self.m.GLOSSARY = json.loads((ROOT/'glossary.json').read_text())['concepts']
        self.m.STATE.update(started_at='2026-10-20 11:00:00')
    def tearDown(self):
        # finish_session can enqueue a report finalizer after saving notes.
        # Drain its child jobs before removing their isolated data directory.
        deadline = time.monotonic() + 4
        while True:
            with self.m.JOBS_LOCK:
                running = any(job['status'] == 'running' for job in self.m.JOBS.values())
            if not running:
                break
            if time.monotonic() >= deadline:
                self.fail('background jobs did not finish before cleanup')
            time.sleep(.01)
        self.tmp.cleanup()
    def test_audio_toggle_does_not_destroy_previous_segment(self):
        r = self.m.WavRecorder()
        a = r.start(); r.wf.writeframes(b'\x01\x00' * 320); r.stop()
        original = a.read_bytes()
        b = r.start(); r.wf.writeframes(b'\x02\x00' * 160); r.stop()
        self.assertNotEqual(a, b)
        self.assertEqual(a.read_bytes(), original)
        with wave.open(str(a)) as w:self.assertEqual(w.getnframes(), 320)
        with wave.open(str(b)) as w:self.assertEqual(w.getnframes(), 160)
    def test_old_glm_configuration_and_provider_keys_preserved(self):
        old = {'llm': {'api_key': 'glm-secret', 'base_url': 'https://old.example/coding/v4', 'model': 'legacy'}, 'threads':4}
        self.assertEqual(learning.select_llm(old)['base'], old['llm']['base_url'])
        new = learning.candidate_config(old, {'provider':'deepseek','api_key':'deep-secret'})
        self.assertEqual(learning.select_llm(new)['key'],'deep-secret')
        glm = learning.candidate_config(new, {'provider':'glm', 'api_key':''})
        self.assertEqual(learning.select_llm(glm)['key'],'glm-secret')
        self.assertEqual(glm['threads'],4)
        self.assertNotIn('secret',json.dumps(learning.public_config(glm)))
    def test_new_topics_are_detected_and_merged(self):
        self.m.commit_text('今天我们讲 learning rate 和 warm up。')
        self.m.commit_text('我们讲 batch size 和 AdamW。')
        self.m.commit_text('学习率仍然很重要。')
        cards=self.m.STATE.snapshot()['cards']
        terms=[c['term'] for c in cards]
        for term in ['学习率','学习率预热','批量大小','AdamW']:self.assertIn(term,terms)
        self.assertEqual(terms.count('学习率'),1)
        lr=next(c for c in cards if c['term']=='学习率')
        self.assertEqual(lr['line_id'],1)
        self.assertIn(3,[x['line_id'] for x in lr['occurrences']])
    def test_previous_line_keyword_does_not_create_false_occurrence(self):
        self.m.commit_text('学习率影响更新步幅。')
        self.m.commit_text('接下来介绍另一个问题。')
        c=next(c for c in self.m.STATE.snapshot()['cards'] if c['term']=='学习率')
        self.assertEqual([o['line_id'] for o in c['occurrences']], [1])

    def test_term_split_by_pause_across_lines_still_matches(self):
        # 老师停顿把「奖励作弊」切成两句：仅当第二句拼上第一句尾巴时才命中
        self.m.commit_text('这一节最后讲防奖励')
        self.m.commit_text('作弊的常见对策。')
        cards=self.m.STATE.snapshot()['cards']
        self.assertIn('奖励作弊',[c['term'] for c in cards])
        card=next(c for c in cards if c['term']=='奖励作弊')
        self.assertEqual(card['line_id'],2)
        self.assertEqual([o['line_id'] for o in card['occurrences']], [2])

    def test_late_ai_card_binds_original_line(self):
        self.m.commit_text('第一段原句')
        self.m.commit_text('第二段无关内容')
        self.m.add_card('新概念','AI','解释','关系','llm','第一段原句',1)
        c=self.m.STATE.snapshot()['cards'][0]
        self.assertEqual(c['line_id'],1)
        self.assertEqual(c['t'],self.m.STATE.snapshot()['lines'][0]['t'])
    def test_review_persists_and_exports_conversation(self):
        self.m.commit_text('为什么学习率不能太大？')
        r=self.m.add_review({'line_id':1})
        self.m.LLM_HOLDER['llm']={'key':'fake'}
        self.m.llm_post=lambda *a,**k:'步幅过大可能越过目标附近。'
        jid=self.m.ask_review({'review_id':r['id'],'question':'举个例子'})
        for _ in range(100):
            if self.m.JOBS[jid]['status']!='running':break
            time.sleep(.01)
        self.assertEqual(self.m.JOBS[jid]['status'],'done')
        persisted=json.loads(next((self.m.BASE/'sessions').glob('*.json')).read_text())
        self.assertEqual(len(persisted['reviews'][0]['messages']),2)
        self.assertIn('举个例子',self.m.build_notes_markdown())
        self.assertIn('步幅过大',self.m.build_notes_markdown())
    def test_summary_includes_lecture_tail(self):
        lines=[{'t':str(i),'text':('甲'*1000 if i<29 else '最后主题精度')} for i in range(30)]
        calls=[]
        def fake(llm,msgs,**kw):
            calls.append(msgs[-1]['content'])
            return '摘要：'+ ('最后主题精度' if '最后主题精度' in msgs[-1]['content'] else '前段')
        result=learning.summarize({},lines,[],call=fake)
        self.assertTrue(any('最后主题精度' in c for c in calls[:-1]))
        self.assertIn('最后主题精度',result)
    def test_summary_failure_does_not_lose_notes(self):
        self.m.SESSION['started'] = True
        self.m.commit_text('课堂最后一句')
        self.m.add_review({})
        self.m.LLM_ON['flag']=True;self.m.LLM_HOLDER['llm']={'key':'fake'}
        self.m.llm_post=lambda *a,**k: (_ for _ in ()).throw(RuntimeError('请求超时'))
        self.m.finish_session()
        snap=self.m.STATE.snapshot()
        self.assertEqual(snap['summary_status'],'error')
        self.assertIn('课堂最后一句',Path(snap['note_file']).read_text())
        self.assertTrue(list((self.m.BASE/'sessions').glob('*.json')))
    def test_finish_waits_for_asr_tail(self):
        self.m.SESSION['started'] = True
        def late():
            time.sleep(.05);self.m.commit_text('最后的转写');self.m.ASR_DONE.set()
        t=threading.Thread(target=late);self.m.ASR_THREAD=t;t.start()
        path=self.m.finish_session();t.join()
        self.assertIn('最后的转写',Path(path).read_text())
    def test_mark_in_progress_speech_binds_after_commit(self):
        self.m.commit_text('上一段已经结束')
        self.m.STATE.update(partial='当前老师正在讲的内容')
        r=self.m.add_review({})
        self.assertEqual(r['context'],'当前老师正在讲的内容')
        self.assertEqual(r['line_id'],2)
        self.m.commit_text('当前老师正在讲的内容，完整原句。')
        r=self.m.STATE.snapshot()['reviews'][0]
        self.assertFalse(r['pending_line'])
        self.assertIn('完整原句',r['context'])

    def test_ffmpeg_source_closes_owned_process(self):
        read_fd, write_fd = os.pipe()
        stdout = os.fdopen(read_fd, 'rb', buffering=0)
        process = Mock(stdout=stdout)
        process.poll.return_value = None
        os.write(write_fd, struct.pack('<ff', .25, .5))
        os.close(write_fd)
        with patch.object(self.m.subprocess, 'Popen', return_value=process):
            source = self.m.gen_ffmpeg('0')
            self.assertEqual(next(source).tolist(), [.25, .5])
            source.close()
        self.assertTrue(stdout.closed)
        process.terminate.assert_called_once()
        process.wait.assert_called_once_with(timeout=3)

    def test_ffmpeg_stop_does_not_wait_forever_for_audio(self):
        read_fd, write_fd = os.pipe()
        stdout = os.fdopen(read_fd, 'rb', buffering=0)
        process = Mock(stdout=stdout)
        process.poll.return_value = None
        finished = threading.Event()
        def consume():
            list(self.m.gen_ffmpeg('0'))
            finished.set()
        try:
            with patch.object(self.m.subprocess, 'Popen', return_value=process):
                thread = threading.Thread(target=consume, daemon=True)
                thread.start()
                time.sleep(.02)
                self.m.STOP['flag'] = True
                self.assertTrue(finished.wait(2))
                thread.join(1)
            process.terminate.assert_called_once()
        finally:
            os.close(write_fd)
            if not stdout.closed:
                stdout.close()

    def test_duplicate_question_job_is_not_issued_twice(self):
        count=[];event=threading.Event()
        def fn():count.append(1);event.wait(1)
        a=self.m.start_job('ask',fn,'review-1');b=self.m.start_job('ask',fn,'review-1')
        self.assertEqual(a,b);event.set()
        for _ in range(100):
            if self.m.JOBS[a]['status']!='running':break
            time.sleep(.01)
        self.assertEqual(len(count),1)

if __name__=='__main__':unittest.main()
