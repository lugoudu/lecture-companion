"""rebuild_notes.py 非破坏化与概念卡跨行去重（临时目录伪造 transcript，不触真实目录）。"""
import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def load_rebuild():
    spec = importlib.util.spec_from_file_location('rebuild_notes_isolated', ROOT / 'rebuild_notes.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


TRANSCRIPT = """**[00:10]** 先讲学习率的基本设定。
**[01:20]** 再回到学习率衰减的细节。
"""
GLOSSARY_FIXTURE = [{"zh": "学习率", "en": ["learning rate"], "cat": "训练", "ex": "控制步长的超参数。"}]


class RebuildNotesTests(unittest.TestCase):
    def setUp(self):
        self.mod = load_rebuild()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.rec = self.root / 'recordings'
        self.notes = self.root / 'notes'
        self.rec.mkdir()
        self.notes.mkdir()
        (self.rec / 'transcript-20261014-210229.md').write_text(TRANSCRIPT, encoding='utf-8')
        self.patcher = patch.object(self.mod, 'load_glossary', return_value=GLOSSARY_FIXTURE)
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop()
        self.tmp.cleanup()

    def run_rebuild(self, **kwargs):
        self.mod.rebuild('20261014-210229', rec_dir=self.rec,
                         notes_dir=self.notes, **kwargs)

    def test_missing_notes_are_created(self):
        self.run_rebuild()
        out = self.notes / 'notes-20261014-210229.md'
        self.assertTrue(out.exists())
        self.assertIn('先讲学习率', out.read_text(encoding='utf-8'))

    def test_existing_notes_not_overwritten_by_default(self):
        original = self.notes / 'notes-20261014-210229.md'
        original.write_text('人工笔记与 AI 总结', encoding='utf-8')
        self.run_rebuild()
        self.assertEqual(original.read_text(encoding='utf-8'), '人工笔记与 AI 总结')
        rebuilt = self.notes / 'notes-20261014-210229-重建.md'
        self.assertTrue(rebuilt.exists())
        self.assertIn('先讲学习率', rebuilt.read_text(encoding='utf-8'))

    def test_force_overrides_only_with_confirmation(self):
        original = self.notes / 'notes-20261014-210229.md'
        original.write_text('人工笔记与 AI 总结', encoding='utf-8')
        self.run_rebuild(force=True, confirm=lambda prompt: False)
        self.assertEqual(original.read_text(encoding='utf-8'), '人工笔记与 AI 总结')
        self.assertTrue((self.notes / 'notes-20261014-210229-重建.md').exists())
        self.run_rebuild(force=True, confirm=lambda prompt: True)
        self.assertIn('先讲学习率', original.read_text(encoding='utf-8'), '确认后允许覆盖')

    def test_same_concept_recorded_once_across_lines(self):
        self.run_rebuild()
        out = (self.notes / 'notes-20261014-210229.md').read_text(encoding='utf-8')
        self.assertEqual(out.count('### 学习率'), 1, '同一概念跨行只记首现')
        self.assertIn('概念卡片（1 张）', out)

    def test_microsecond_session_ts_is_accepted(self):
        (self.rec / 'transcript-20261020-150532-055240.md').write_text(TRANSCRIPT, encoding='utf-8')
        self.mod.rebuild('20261020-150532-055240', rec_dir=self.rec, notes_dir=self.notes)
        self.assertTrue((self.notes / 'notes-20261020-150532-055240.md').exists())


if __name__ == '__main__':
    unittest.main()
