"""clean_notes.py 整理行为：100 分钟以上时间戳不得被静默丢弃（fixtures 临时目录，不触真实 notes/）。"""
import importlib.util
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_clean_notes():
    spec = importlib.util.spec_from_file_location('clean_notes_isolated', ROOT / 'clean_notes.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


NOTE = """# 课堂笔记 · 2026-10-14 21:02

## 概念卡片
### 学习率　`训练`　00:10

## 逐字稿
**[00:10]** 讲解呃学习率。
**[100:00]** 这一段讲 scaling law 的计算量。
**[135:30]** 最后总结 loss 曲线。
"""


class CleanNotesTests(unittest.TestCase):
    def setUp(self):
        self.clean = load_clean_notes()
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def note(self, text=NOTE):
        path = self.dir / 'notes-20261014-210229.md'
        path.write_text(text, encoding='utf-8')
        return path

    def test_timestamps_over_99_minutes_survive_cleaning(self):
        path = self.note()
        segs, cards, _ = self.clean.parse(path)
        starts = [t for t, _ in segs]
        # 100:00 与 135:30 必须被解析为段落起点，而不是被正则丢弃。
        self.assertIn(6000, starts)
        self.assertIn(8130, starts)
        self.clean.process(path)
        out = (self.dir / 'notes-20261014-210229-整理.md').read_text(encoding='utf-8')
        self.assertIn('100:00', out)
        self.assertIn('135:30', out)
        self.assertIn('scaling law', out)

    def test_two_digit_minutes_still_parse(self):
        path = self.note()
        segs, _, _ = self.clean.parse(path)
        self.assertIn(10, [t for t, _ in segs])

    def test_minute_overflow_timestamps_round_trip(self):
        # ts_fmt 用 %02d 输出 100:00；新 SEG_RE（\\d+ 分钟）必须能读回自己的输出。
        self.assertEqual(self.clean.ts_fmt(6000), '100:00')
        path = self.note()
        self.clean.process(path)
        cleaned = (self.dir / 'notes-20261014-210229-整理.md').read_text(encoding='utf-8')
        _, cards, _ = self.clean.parse(path)  # 源文件解析不受影响
        self.assertIn('**[100:00]**', cleaned)


if __name__ == '__main__':
    unittest.main()
