#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""glossary.json → hotwords.txt 同步脚本：防止热词文件与词典漂移。

用法：
  python3 scripts/gen_hotwords.py            # 重新生成（内容一致时不改写，幂等）
  python3 scripts/gen_hotwords.py --check    # 只报告漂移：按归一键集合比较，漂移时退出码 1

去重键与 eval_glossary.py 的 norm 一致（去空格/连字符＋小写），
即「GLM-130B / glm 130b」这类书写变体只保留词典中先出现的写法。

注意：hotwords.txt 只喂流式引擎（asr_mode=streaming）；two_pass 模式不加载热词
（见 docs/TWO_PASS_ASR_2026-10-21.md 已知限制）。改词典后请重跑本脚本。
"""
import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_GLOSSARY = ROOT / "glossary.json"
DEFAULT_OUTPUT = ROOT / "hotwords.txt"


def norm(s):
    """与 eval_glossary.py 同一归一键：去空格/连字符＋小写。"""
    return re.sub(r"[\s\-–]+", "", s).lower()


def generate(glossary_path=DEFAULT_GLOSSARY):
    """展开 concepts 的 zh＋en 别名，按 norm 去重（保留首个书写形式）逐行输出。"""
    data = json.loads(Path(glossary_path).read_text(encoding="utf-8"))
    items = data["concepts"] if isinstance(data, dict) else data
    seen, lines = set(), []
    for it in items:
        for term in [it["zh"]] + list(it.get("en") or []):
            term = (term or "").strip()
            if not term:
                continue
            key = norm(term)
            if key in seen:
                continue
            seen.add(key)
            lines.append(term)
    return lines


def render(lines):
    return "\n".join(lines) + "\n" if lines else ""


def read_current(path):
    p = Path(path)
    if not p.is_file():
        return None
    return [l.strip() for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def check(glossary_path=DEFAULT_GLOSSARY, output_path=DEFAULT_OUTPUT):
    """集合（按 norm）比较，行序差异不算漂移。返回漂移条数。"""
    generated = generate(glossary_path)
    current = read_current(output_path)
    if current is None:
        print("hotwords.txt 不存在：%s" % output_path)
        return len(generated)
    gen = {norm(t): t for t in generated}
    cur = {norm(t): t for t in current}
    missing = [gen[k] for k in sorted(set(gen) - set(cur))]
    extra = [cur[k] for k in sorted(set(cur) - set(gen))]
    for t in missing:
        print("缺失（词典有、热词无）：%s" % t)
    for t in extra:
        print("多余（热词有、词典无）：%s" % t)
    print("检查：生成 %d 条 / 现存 %d 条；缺失 %d，多余 %d"
          % (len(generated), len(current), len(missing), len(extra)))
    return len(missing) + len(extra)


def main(argv=None):
    ap = argparse.ArgumentParser(description="glossary.json → hotwords.txt 同步")
    ap.add_argument("--check", action="store_true", help="只报告漂移不改写；漂移时退出码 1")
    ap.add_argument("--glossary", default=str(DEFAULT_GLOSSARY), help="glossary.json 路径（默认项目根）")
    ap.add_argument("--output", default=str(DEFAULT_OUTPUT), help="hotwords.txt 路径（默认项目根）")
    args = ap.parse_args(argv)
    if args.check:
        return 1 if check(args.glossary, args.output) else 0
    lines = generate(args.glossary)
    body = render(lines)
    out = Path(args.output)
    if out.is_file() and out.read_text(encoding="utf-8") == body:
        print("hotwords.txt 已同步：%d 条，未改写。" % len(lines))
        return 0
    out.write_text(body, encoding="utf-8")
    print("已写入 %s：%d 条。" % (out, len(lines)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
