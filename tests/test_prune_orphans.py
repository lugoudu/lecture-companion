"""prune_orphans.py 清单正确性与不删除保证（全部使用临时目录复刻真实命名模式，不触真实数据目录）。"""
import importlib.util
import json
import sys
import tempfile
import unittest
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def load_prune():
    spec = importlib.util.spec_from_file_location('prune_orphans_isolated',
                                                  ROOT / 'scripts' / 'prune_orphans.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def wav_bytes(seconds=10):
    """构造真实的 16k 单声道 wav 字节；seconds=0 时是只有文件头的空壳。"""
    buffer = tempfile.SpooledTemporaryFile()
    try:
        with wave.open(buffer, 'wb') as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            if seconds:
                wf.writeframes(b'\x00\x00' * 16000 * seconds)
        buffer.seek(0)
        return buffer.read()
    finally:
        buffer.close()


class PruneOrphansTests(unittest.TestCase):
    def setUp(self):
        self.prune = load_prune()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / 'recordings').mkdir()
        (self.root / 'notes').mkdir()
        (self.root / 'sessions').mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def add_wav(self, ts, seconds=10, part=None, size=None):
        name = 'lecture-%s.wav' % ts if part is None else 'lecture-%s-part%03d.wav' % (ts, part)
        data = b'\x00' * size if size is not None else wav_bytes(seconds)
        path = self.root / 'recordings' / name
        path.write_bytes(data)
        return path

    def add(self, folder, name, text='x'):
        path = self.root / folder / name
        path.write_text(text, encoding='utf-8')
        return path

    def family_map(self):
        return {f['key']: f for f in self.prune.build_report(self.root)['families']}

    def test_same_hour_multi_lesson_families_stay_separate(self):
        """复刻本机 2026-10-15 同小时三节课 + 独立转写课：按小时聚类会并族，必须分开。"""
        self.add_wav('20261015-100038')
        self.add('notes', 'notes-20261015-100038.md')
        self.add_wav('20261015-101510')
        self.add('notes', 'notes-20261015-101525.md')      # 旧课漂移 15 秒
        self.add('recordings', 'transcript-20261015-101844.md')  # 与上一节仅差 3.3 分钟
        self.add('notes', 'notes-20261015-101852.md')
        self.add_wav('20261015-103748')
        self.add('notes', 'notes-20261015-103750.md')
        families = self.family_map()
        self.assertEqual(set(families), {'20261015-100038', '20261015-101510',
                                         '20261015-101844', '20261015-103748'})
        notes_101525 = [f['rel'] for f in families['20261015-101510']['files']
                        if f['kind'] == 'notes']
        self.assertTrue(any('notes-20261015-101525.md' in rel for rel in notes_101525),
                        '漂移 15 秒的 notes 必须归入 101510 族，而不是并进 101844')
        notes_101852 = [f['rel'] for f in families['20261015-101844']['files']
                        if f['kind'] == 'notes']
        self.assertTrue(any('notes-20261015-101852.md' in rel for rel in notes_101852))
        self.assertTrue(all(f['kind'] == 'legacy' for f in families.values()),
                        '有笔记/转写的旧课默认保护为 legacy')

    def test_same_hour_pair_on_1021_stays_separate(self):
        self.add_wav('20261021-113135', part=1)
        self.add_wav('20261021-113913', part=1)
        families = self.family_map()
        self.assertEqual(set(families), {'20261021-113135', '20261021-113913'})
        self.assertTrue(all(f['kind'] == 'orphan' for f in families.values()))

    def test_microsecond_part_files_belong_to_one_family(self):
        self.add_wav('20261020-150532-055240', part=1)
        self.add_wav('20261020-150532-055240', part=2)
        families = self.family_map()
        self.assertEqual(len(families), 1)
        self.assertEqual(len(families['20261020-150532-055240']['files']), 2)

    def test_broken_header_only_wav_is_flagged(self):
        self.add_wav('20261014-210229', size=44)          # 实测 44B 纯 WAV 头
        families = self.family_map()
        family = families['20261014-210229']
        self.assertEqual(family['kind'], 'broken')
        self.assertTrue(family['files'][0]['broken'])

    def test_tracked_families_are_not_orphans(self):
        self.add_wav('20261021-193609-987133', part=1)
        self.add('sessions', '20261021-193609-987133.json', '{}')
        report = self.prune.build_report(self.root)
        family = report['families'][0]
        self.assertEqual(family['kind'], 'tracked')
        self.assertEqual(report['totals']['tracked'], 1)
        self.assertNotIn('orphan', report['totals'])

    def test_list_mode_never_deletes(self):
        keep = self.add_wav('20261015-101510')
        self.prune.main(['--data-dir', str(self.root)])
        self.assertTrue(keep.is_file())

    def test_apply_requires_ts_and_refuses_tracked(self):
        tracked = self.add_wav('20261021-193609-987133', part=1)
        self.add('sessions', '20261021-193609-987133.json', '{}')
        with self.assertRaises(SystemExit):
            self.prune.main(['--data-dir', str(self.root), '--apply'])
        self.assertEqual(self.prune.main(['--data-dir', str(self.root), '--apply',
                                          '--ts', '20261021-193609-987133']), 1)
        self.assertTrue(tracked.is_file(), '在档课不允许通过本工具删除')

    def test_apply_deletes_only_confirmed_files_of_one_family(self):
        target_a = self.add_wav('20261015-101510')
        notes_a = self.add('notes', 'notes-20261015-101525.md')
        target_b = self.add_wav('20261015-103748')
        answers = iter([True, False])                     # 第一个文件删，第二个保留
        code = self.prune.main(['--data-dir', str(self.root), '--apply',
                                '--ts', '20261015-101510', ], confirm=lambda p: next(answers))
        self.assertEqual(code, 0)
        self.assertFalse(target_a.is_file())
        self.assertTrue(notes_a.is_file(), '答 n 的文件必须保留')
        self.assertTrue(target_b.is_file(), '其它家族不受影响')

    def test_apply_skips_everything_on_interrupt_style_refusal(self):
        target = self.add_wav('20261015-101510')
        self.prune.main(['--data-dir', str(self.root), '--apply', '--ts', '20261015-101510'],
                        confirm=lambda p: False)
        self.assertTrue(target.is_file(), '全部拒绝时一个文件都不删')

    def test_json_output_is_parseable(self):
        self.add_wav('20261015-101510')
        import contextlib, io  # noqa: E401
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            self.prune.main(['--data-dir', str(self.root), '--json'])
        report = json.loads(buffer.getvalue())
        self.assertEqual(report['families'][0]['key'], '20261015-101510')


if __name__ == '__main__':
    unittest.main()
