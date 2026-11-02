import copy
import json
from pathlib import Path
import threading
import unittest
from unittest.mock import Mock, patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError
import wave

import test_native_backend as fixtures
from asr_two_pass import RefinementQueue
import recording_access


class TranscriptEditTests(unittest.TestCase):
    setUp = fixtures.NativeBackendTests.setUp
    tearDown = fixtures.NativeBackendTests.tearDown
    request = fixtures.NativeBackendTests.request

    def line(self, text='首次识别', **kw):
        return self.c.commit_text(text, **kw)

    def post(self, path, body):
        status, data = self.request('/api/v1/' + path, body)
        self.assertEqual(status, 200, data)
        return data

    def test_edit_lock_survives_late_refinement_and_persists(self):
        ident = self.line(provisional=True)
        before = self.c.STATE.delta()
        self.post('line/update', {'line_id': ident, 'text': '用户改正'})
        self.c.commit_text('晚到校正', line_id=ident)
        delta = self.c.STATE.delta(self.c.SESSION_ID, ident, before['revision'])
        line = delta['updated_lines'][0]
        self.assertEqual(line['text'], '用户改正')
        self.assertEqual(line['first_pass_text'], '首次识别')
        self.assertTrue(line['locked']); self.assertTrue(line['edited_at'])
        self.assertFalse(line['provisional'])
        self.assertFalse(self.c.can_refine(ident))
        saved = json.loads(next((self.root/'sessions').glob('*.json')).read_text())
        self.assertEqual(saved['lines'][0]['text'], '用户改正')
        self.c.SAVE['flag'] = True
        self.post('line/update', {'line_id':ident, 'text':'最终原文'})
        self.assertIn('最终原文', self.c.transcript_path().read_text())

    def test_merge_references_audio_and_stable_cursor(self):
        a = self.line('解释梯度下降', audio=[{'file':'a.wav','start':0,'end':1}])
        b = self.line('梯度下降算法', audio=[{'file':'b.wav','start':0,'end':2}])
        self.c.PAUSE['flag'] = True
        self.post('note', {'line_id': b, 'text': '补充'})
        self.c.add_review({'line_id':b})
        with self.c.STATE.lock:
            self.c.STATE.d['cards'] = [{'id':1, 'line_id':b, 'occurrences':[{'line_id':b,'t':'x'}]}]
        before = self.c.STATE.delta()
        self.post('line/merge', {'line_ids':[a,b]})
        delta = self.c.STATE.delta(self.c.SESSION_ID, b, before['revision'])
        self.assertEqual(delta['removed_lines'], [b])
        line = delta['updated_lines'][0]
        self.assertEqual(line['id'], a); self.assertEqual(line['text'], '解释梯度下降算法')
        self.assertEqual(len(line['audio']), 2)
        self.assertTrue(line['locked'])
        for key in ('cards','reviews','notes'):
            self.assertEqual(delta[key][0]['line_id'], a)
        self.assertEqual(delta['cards'][0]['occurrences'][0]['line_id'], a)
        self.assertEqual(self.line('新一段'), 3)
        after = self.c.STATE.delta(self.c.SESSION_ID, b, delta['revision'])
        self.assertEqual([l['id'] for l in after['lines']], [3])
        self.post('line/undo', {'line_id':a})
        snapshot = self.c.STATE.snapshot()
        self.assertEqual(snapshot['lines'][0]['text'], '解释梯度下降')
        self.assertEqual([l['id'] for l in snapshot['lines']], [a,3])

    def test_merge_rejects_nonconsecutive_and_provisional(self):
        self.line('一'); self.line('二', provisional=True); self.line('三')
        for ids, code in (([1,3],'not_adjacent'),([1,2],'line_provisional'),([1,1],'not_adjacent')):
            status, result = self.request('/api/v1/line/merge', {'line_ids':ids})
            self.assertEqual(status,409); self.assertEqual(result['error']['code'],code)
        self.assertEqual(len(self.c.STATE.snapshot()['lines']),3)

    def test_merge_supports_chained_merges_after_id_gap(self):
        # LC-009：合并 [1,2] 保留 1 删除 2 形成编号空洞后，1 与 3 数组位置仍相邻，可继续合并。
        one = self.line('第一段'); two = self.line('第二段'); three = self.line('第三段')
        self.c.add_review({'line_id': three})
        self.post('line/merge', {'line_ids':[one, two]})
        result = self.post('line/merge', {'line_ids':[one, three]})
        line = result['line']
        self.assertEqual(line['id'], one)
        self.assertEqual(line['text'], '第一段第二段第三段')
        snapshot = self.c.STATE.snapshot()
        self.assertEqual([l['id'] for l in snapshot['lines']], [one])
        self.assertEqual([item['id'] for item in snapshot['removed_lines']], [two, three])
        # 引用迁移跟随二次合并：第三段上的复习项改指保留行。
        self.assertEqual(snapshot['reviews'][0]['line_id'], one)
        # 已被合并删除的段落再参与合并：404 而不是 409。
        status, result = self.request('/api/v1/line/merge', {'line_ids':[one, three]})
        self.assertEqual(status, 404); self.assertEqual(result['error']['code'], 'line_not_found')

    def test_merge_rejects_result_over_single_text_limit(self):
        # 合并产物受同一单段上限约束（transcript_tools.MAX_TEXT_CHARS）：超限在改动状态前拒绝。
        self.line('甲'*20000); self.line('乙'*20000)
        before = copy.deepcopy(self.c.STATE.snapshot())
        status, result = self.request('/api/v1/line/merge', {'line_ids':[1,2]})
        self.assertEqual(status,400); self.assertEqual(result['error']['code'],'text_too_long')
        self.assertEqual(self.c.STATE.snapshot(), before)  # 无半截合并、无 undo 历史污染
        # 合并产物未超限时行为不变（相邻两段，20000 + 9999 ≤ 30000）。
        third = self.c.commit_text('丙'*9999)
        status, result = self.request('/api/v1/line/merge', {'line_ids':[2, third]})
        self.assertEqual(status,200, result)
        self.assertEqual(len(result['line']['text']), 29999)

    def test_undo_keeps_ten_texts_and_manual_lock(self):
        ident = self.line('0')
        for i in range(12): self.post('line/update', {'line_id':ident,'text':str(i+1)})
        self.assertEqual(len(self.c.STATE.snapshot()['lines'][0]['revisions']),10)
        for _ in range(10): self.post('line/undo', {'line_id':ident})
        line = self.c.STATE.snapshot()['lines'][0]
        self.assertEqual(line['text'],'2'); self.assertTrue(line['locked'])
        self.assertEqual(self.request('/api/v1/line/undo', {'line_id':ident})[0],409)

    def test_note_crud_export_and_null_delta(self):
        # LC-009：录音 running 态（未暂停）即可直接增删改笔记，不再要求暂停。
        a = self.line('原文甲'); self.line('原文乙')
        self.assertFalse(self.c.PAUSE['flag'])
        note = self.post('note', {'line_id':a, 'text':'补充甲'})['note']
        independent = self.post('note', {'line_id':None, 'text':'总结笔记'})['note']
        self.post('note/update', {'id':note['id'], 'text':'修改甲\n第二行'})
        before = self.c.STATE.delta()
        markdown = self.c.build_notes_markdown()
        self.assertLess(markdown.index('原文甲'), markdown.index('笔记：修改甲'))
        self.assertLess(markdown.index('笔记：修改甲'), markdown.index('原文乙'))
        self.assertTrue(markdown.endswith('> 笔记：总结笔记'))
        unchanged = self.c.STATE.delta(self.c.SESSION_ID,2,before['revision'])
        self.assertIsNone(unchanged['notes'])
        self.post('note/delete', {'id':independent['id']})
        changed = self.c.STATE.delta(self.c.SESSION_ID,2,before['revision'])
        self.assertEqual(len(changed['notes']),1)
        self.assertEqual(changed['notes'][0]['id'],note['id'])

    def test_closed_and_wrong_session_reject_all_mutations(self):
        self.line(); self.line('次段')
        note = self.post('note', {'text':'个人笔记'})['note']
        status, result = self.request('/api/v1/line/update', {'line_id':1,'text':'错误会话','session_id':'old'})
        self.assertEqual(status,409); self.assertEqual(result['error']['code'],'lesson_closed')
        before = copy.deepcopy(self.c.STATE.snapshot())
        self.c.STOP['flag'] = True
        for path, body in [('line/update',{'line_id':1,'text':'新'}),('line/merge',{'line_ids':[1,2]}),
                           ('line/undo',{'line_id':1}),('note',{'text':'新'}),
                           ('note/update',{'id':note['id'],'text':'新'}),('note/delete',{'id':note['id']})]:
            status, result = self.request('/api/v1/'+path,body)
            self.assertEqual(status,409); self.assertEqual(result['error']['code'],'lesson_closed')
        self.assertEqual(self.c.STATE.snapshot(),before)

    def test_idempotency_does_not_duplicate_undo_history(self):
        self.line()
        for _ in range(2):
            self.assertEqual(self.request('/api/v1/line/update',{'line_id':1,'text':'正确'},key='same-edit')[0],200)
        self.assertEqual(len(self.c.STATE.snapshot()['lines'][0]['revisions']),1)

    def test_failed_persistence_does_not_report_success(self):
        self.line()
        with patch.object(self.c, 'persist_session', side_effect=OSError('disk full')):
            self.assertEqual(self.request('/api/v1/line/update', {'line_id':1,'text':'需保存'})[0],500)

    def test_cancel_waiting_refinement_and_guard_inflight(self):
        entered, release = threading.Event(), threading.Event()
        def refine(_):
            entered.set(); release.wait(3); return '晚到的模型文字'
        refiner = Mock(); refiner.transcribe.side_effect = refine
        work = RefinementQueue(refiner, self.c.commit_text, lambda _:None, self.c.can_refine)
        self.c.REFINEMENT_QUEUE = work
        try:
            self.line('一',provisional=True); self.line('二',provisional=True)
            work.submit(1,'一',[0]); self.assertTrue(entered.wait(1))
            work.submit(2,'二',[0])
            self.post('line/update',{'line_id':1,'text':'手改一'})
            self.post('line/update',{'line_id':2,'text':'手改二'})
            self.assertTrue(work.queue.empty())
        finally:
            release.set(); work.close()
        self.assertEqual([l['text'] for l in self.c.STATE.snapshot()['lines']],['手改一','手改二'])
        self.assertEqual(refiner.transcribe.call_count,1)
        self.assertFalse(work.thread.is_alive())

    def make_audio(self, name=None, seconds=3):
        directory = self.root/'recordings'; directory.mkdir(exist_ok=True)
        path = directory/(name or ('lecture-'+self.c.SESSION_TS+'-part001.wav'))
        with wave.open(str(path),'wb') as wav:
            wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(16000)
            wav.writeframes(b'\0\0'*16000*seconds)
        return path

    def test_audio_ranges_and_cross_lesson_path_rejection(self):
        path = self.make_audio(); original = path.read_bytes()
        other = self.make_audio('lecture-19990101-part001.wav')
        url = self.base+'/api/v1/audio?recording='+path.name
        for header, expected in [('bytes=0-43',original[:44]),('bytes=-9',original[-9:]),('bytes=44-',original[44:])]:
            with urlopen(Request(url,headers={'Range':header})) as response:
                self.assertEqual(response.status,206); self.assertEqual(response.read(),expected)
                self.assertTrue(response.headers['Content-Range'].startswith('bytes '))
        for header in ('bytes=9999999-', 'bytes=2-1','bytes=0-1,5-6'):
            with self.assertRaises(HTTPError) as cm: urlopen(Request(url,headers={'Range':header}))
            self.assertEqual(cm.exception.code,416)
        for name in ('../config.json',other.name):
            self.assertEqual(self.request('/api/v1/audio?recording='+name)[0],404)
        self.assertEqual(path.read_bytes(),original)

    def test_legacy_read_is_in_memory_only_and_estimates_are_labeled(self):
        path = self.make_audio(seconds=30)
        snap = self.c.STATE.snapshot(); snap['lines']=[{'id':1,'t':'00:10','text':'甲'}, {'id':2,'t':'00:20','text':'乙'}]
        snap.pop('notes',None)
        folder = self.root/'sessions'; folder.mkdir(exist_ok=True)
        archive = folder/(self.c.SESSION_TS+'.json'); archive.write_text(json.dumps(snap))
        original, stat = archive.read_bytes(), archive.stat().st_mtime_ns
        loaded = self.c.load_session(self.c.SESSION_TS)
        self.assertEqual(loaded['notes'],[])
        span = loaded['lines'][1]['audio'][0]
        self.assertTrue(span['approximate']); self.assertEqual(span['start'],9.5)
        self.assertIn('file='+self.c.SESSION_TS,span['url'])
        self.assertEqual(archive.read_bytes(),original); self.assertEqual(archive.stat().st_mtime_ns,stat)
        self.make_audio('lecture-'+self.c.SESSION_TS+'-part002.wav')
        multiple = self.c.load_session(self.c.SESSION_TS)
        self.assertNotIn('audio',multiple['lines'][0]); self.assertEqual(len(multiple['recordings']),2)

    def test_recording_spans_cover_save_toggle_without_overwrite(self):
        import numpy as np
        original = self.make_audio(); before = original.read_bytes()
        recorder = self.c.RECORDER
        first = recorder.start()
        self.assertNotEqual(first,original)
        recorder.write(np.zeros(16000)); recorder.stop()
        recorder.write(np.zeros(8000))  # unsaved audio advances timeline
        second = recorder.start(); recorder.write(np.zeros(16000)); recorder.stop()
        spans = recorder.spans(8000,32000)
        self.assertEqual([(s['file'],s['start'],s['end']) for s in spans],
                         [(first.name,.5,1),(second.name,0,.5)])
        self.assertEqual(original.read_bytes(),before)
        self.assertAlmostEqual(recording_access.duration(second),1)

    def test_legacy_single_file_name_and_symlink_escape(self):
        path = self.make_audio('lecture-'+self.c.SESSION_TS+'.wav')
        snap = self.c.STATE.snapshot()
        self.assertEqual(recording_access.available(self.root,snap),[path.resolve()])
        outside = self.root/'elsewhere.wav'; outside.write_bytes(path.read_bytes())
        link = self.root/'recordings'/('lecture-'+self.c.SESSION_TS+'-part099.wav')
        link.symlink_to(outside)
        self.assertNotIn(link.name,[p.name for p in recording_access.available(self.root,snap)])
