import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load():
    spec = importlib.util.spec_from_file_location('eval_glossary', ROOT / 'eval_glossary.py')
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class EvalGlossaryTests(unittest.TestCase):
    def setUp(self):
        self.m = load()
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        for sub in ('sessions', 'notes', 'recordings'):
            (self.base / sub).mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def write_session(self, name, terms):
        (self.base / 'sessions' / name).write_text(
            json.dumps({'cards': [{'term': t} for t in terms]}, ensure_ascii=False),
            encoding='utf-8')

    def test_cards_come_from_new_sessions_only_and_cleanup_keeps_real_files(self):
        # 预置跑前既有的“真实”数据
        self.write_session('real-2026.json', ['学习率'])
        real_note = self.base / 'notes' / 'notes-real.md'
        real_note.write_text('真实笔记', encoding='utf-8')
        real_tr = self.base / 'recordings' / 'transcript-real.md'
        real_tr.write_text('真实转写', encoding='utf-8')
        snap = self.m.data_snapshot(self.base)
        # 模拟一次测评跑：新增 2 个 session、1 个笔记、1 个转写稿
        self.write_session('new-a.json', ['RLHF', 'PPO'])
        self.write_session('new-b.json', ['RLHF', 'DPO'])
        (self.base / 'notes' / 'notes-new.md').write_text('x', encoding='utf-8')
        (self.base / 'recordings' / 'transcript-new.md').write_text('x', encoding='utf-8')
        self.assertEqual(self.m.cards_from_sessions(snap, self.base),
                         ['RLHF', 'PPO', 'RLHF', 'DPO'])
        removed = self.m.cleanup_new(snap, self.base)
        self.assertEqual(sorted(p.name for p in removed),
                         ['new-a.json', 'new-b.json', 'notes-new.md', 'transcript-new.md'])
        # 既有真实数据原样保留，清理后再取卡片为空
        self.assertTrue((self.base / 'sessions' / 'real-2026.json').exists())
        self.assertTrue(real_note.exists() and real_tr.exists())
        self.assertEqual(self.m.cards_from_sessions(self.m.data_snapshot(self.base), self.base), [])

    def test_unparsable_new_session_is_skipped_but_cleaned(self):
        snap = self.m.data_snapshot(self.base)
        (self.base / 'sessions' / 'bad.json').write_text('{broken', encoding='utf-8')
        self.assertEqual(self.m.cards_from_sessions(snap, self.base), [])
        self.m.cleanup_new(snap, self.base)
        self.assertFalse((self.base / 'sessions' / 'bad.json').exists())

    def test_hit_statistics_use_glossary_canonical_names(self):
        items = self.m.glossary()
        canonical = {}
        for it in items:
            for k in [it['zh']] + it['en']:
                canonical.setdefault(self.m.norm(k), self.m.norm(it['zh']))
        spec = self.m.CLIPS['RLHF']
        hit, miss = self.m.score(['RLHF', '监督微调', 'PPO'], spec['keys'], canonical)
        self.assertEqual(hit, ['RLHF', '监督微调', 'PPO'])
        self.assertEqual(set(miss), set(spec['keys']) - {'RLHF', '监督微调', 'PPO'})


if __name__ == '__main__':
    unittest.main()
