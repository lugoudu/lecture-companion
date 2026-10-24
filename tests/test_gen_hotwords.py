import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load():
    spec = importlib.util.spec_from_file_location('gen_hotwords', ROOT / 'scripts' / 'gen_hotwords.py')
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class GenHotwordsTests(unittest.TestCase):
    def setUp(self):
        self.m = load()
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.glossary = self.base / 'glossary.json'
        self.out = self.base / 'hotwords.txt'
        self.glossary.write_text(json.dumps({'concepts': [
            {'zh': 'GLM-130B', 'en': ['glm-130b', 'glm 130b']},
            {'zh': '奖励作弊', 'en': ['reward hacking', '奖励做弊', '']},
            {'zh': 'π', 'en': []},
        ]}, ensure_ascii=False), encoding='utf-8')
        self.args = ['--glossary', str(self.glossary), '--output', str(self.out)]

    def tearDown(self):
        self.tmp.cleanup()

    def test_alias_expansion_and_norm_dedup(self):
        # zh＋en 全展开；大小写/空格/连字符变体按 norm 去重，保留首个书写形式；空别名跳过
        self.assertEqual(self.m.generate(self.glossary),
                         ['GLM-130B', '奖励作弊', 'reward hacking', '奖励做弊', 'π'])

    def test_write_is_idempotent(self):
        self.assertEqual(self.m.main(self.args), 0)
        first, stamp = self.out.read_text(encoding='utf-8'), self.out.stat().st_mtime_ns
        self.assertEqual(self.m.main(self.args), 0)
        self.assertEqual(self.out.read_text(encoding='utf-8'), first)
        self.assertEqual(self.out.stat().st_mtime_ns, stamp)

    def test_check_uses_set_comparison_and_exit_codes(self):
        self.m.main(self.args)
        self.assertEqual(self.m.main(self.args + ['--check']), 0)
        # 行序不同不算漂移
        lines = self.out.read_text(encoding='utf-8').splitlines()
        self.out.write_text('\n'.join(reversed(lines)) + '\n', encoding='utf-8')
        self.assertEqual(self.m.main(self.args + ['--check']), 0)
        # 缺一条（π）→ 退出码 1
        self.out.write_text('\n'.join(l for l in lines if l != 'π') + '\n', encoding='utf-8')
        self.assertEqual(self.m.main(self.args + ['--check']), 1)
        # 多一条 → 退出码 1
        self.out.write_text('\n'.join(lines) + '\n多余热词\n', encoding='utf-8')
        self.assertEqual(self.m.main(self.args + ['--check']), 1)
        # 文件缺失 → 退出码 1
        self.out.unlink()
        self.assertEqual(self.m.main(self.args + ['--check']), 1)


if __name__ == '__main__':
    unittest.main()
