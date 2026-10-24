#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 recordings/transcript-*.md 重建被误删的 notes-*.md。
卡片用本地词典对转写重新匹配（时间戳沿用转写行的时间）。

非破坏：notes-<ts>.md 已存在时默认写入 notes-<ts>-重建.md；
仅 --force 并通过二次确认才允许覆盖原文件。
用法：.venv/bin/python rebuild_notes.py [--force] 20261014-210229 …（transcript 时间戳后缀列表）"""
import argparse
import datetime
import re
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
from companion import (BASE as _B, GLOSSARY, _key_hit,
                       load_glossary)  # noqa: E402,F401

REC = BASE / "recordings"
NOTES = BASE / "notes"


def _parse_ts(ts):
    """兼容秒级（旧课）与含微秒（SESSION_TS 现行）两种 transcript 后缀。"""
    for fmt in ("%Y%m%d-%H%M%S", "%Y%m%d-%H%M%S-%f"):
        try:
            return datetime.datetime.strptime(ts, fmt)
        except ValueError:
            continue
    raise ValueError(f"无法解析时间戳：{ts}（期望 20261014-210229 或 20261020-150532-055240）")


def rebuild(ts, rec_dir=None, notes_dir=None, force=False, confirm=None):
    rec_dir = Path(rec_dir) if rec_dir is not None else REC
    notes_dir = Path(notes_dir) if notes_dir is not None else NOTES
    src = rec_dir / f"transcript-{ts}.md"
    segs = []
    for line in src.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^\*\*\[(\d+):(\d+)\]\*\*\s?(.*)$", line.strip())
        if m and m.group(3).strip():
            segs.append((int(m.group(1)) * 60 + int(m.group(2)), m.group(3).strip()))
    if not segs:
        print(f"{ts}: 无内容，跳过")
        return
    GLOSSARY.clear()
    GLOSSARY.extend(load_glossary())
    cards, seq = [], [0]
    seen = set()                            # 同概念只记首现（跨行去重）
    prev = ""
    for t, text in segs:
        window = (prev + " " + text).strip()   # 与 commit_text 同款跨句窗口
        prev = text[-50:]
        joined = re.sub(r"[\s\-–]+", "", window.lower())
        joined = re.sub(r"[a-z0-9]{4,}",
                        lambda m: re.sub(r"^(.+?)\1+$", r"\1", m.group(0)), joined)
        nospace = re.sub(r"\s+", "", window)
        used = []
        for g in GLOSSARY:
            for key in [g["zh"]] + g["en"]:
                if _key_hit(key, joined, nospace):
                    if any(key in u for u in used):
                        break
                    used.append(key)
                    k = re.sub(r"\s+", "", g["zh"].lower())
                    if k in seen:
                        break
                    seen.add(k)
                    seq[0] += 1
                    cards.append({"id": seq[0], "term": g["zh"], "cat": g["cat"],
                                  "ex": g["ex"], "why": "", "src": "glossary",
                                  "t": "%02d:%02d" % (t // 60, t % 60),
                                  "context": text[:160]})
                    break
    when = _parse_ts(ts)
    notes_dir.mkdir(parents=True, exist_ok=True)
    out = notes_dir / f"notes-{ts}.md"
    if out.exists():
        fallback = notes_dir / f"notes-{ts}-重建.md"
        if not force:
            out = fallback
            print(f"{ts}: notes-{ts}.md 已存在，默认改写 {out.name}（--force 可请求覆盖原文件）")
        else:
            answer = confirm(f"notes-{ts}.md 已存在，覆盖将丢失其中的人工笔记与 AI 总结。确认覆盖？[y/N] ") \
                if confirm else _ask(f"notes-{ts}.md 已存在，覆盖将丢失其中的人工笔记与 AI 总结。确认覆盖？[y/N] ")
            if not answer:
                out = fallback
                print(f"{ts}: 未确认覆盖，改为写入 {out.name}")
            else:
                print(f"{ts}: 按确认覆盖 {out.name}")
    lines = ["# 课堂笔记 · %s\n" % when.strftime("%Y-%m-%d %H:%M"),
             "> （从 recordings/transcript-%s.md 重建：原始笔记文件丢失，"
             "卡片按词典重新匹配，时间戳沿用转写稿）\n" % ts,
             "## 概念卡片（%d 张）\n" % len(cards)]
    for c in cards:
        lines.append("### %s　`%s`　%s" % (c["term"], c["cat"], c["t"]))
        lines.append(c["ex"])
        if c["context"]:
            lines.append("> 原句：%s" % c["context"])
        lines.append("")
    lines.append("## 逐字稿\n")
    for t, text in segs:
        lines.append("**[%02d:%02d]** %s\n" % (t // 60, t % 60, text))
    out.write_text("\n".join(lines), encoding="utf-8")
    print(f"{ts}: 重建 {len(segs)} 句、{len(cards)} 张卡 → {out.name}")


def _ask(prompt):
    try:
        return input(prompt).strip().lower() in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        return False


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="从 transcript 重建课堂笔记（非破坏）")
    ap.add_argument("ts_list", nargs="+", help="transcript 时间戳后缀，如 20261014-210229")
    ap.add_argument("--force", action="store_true",
                    help="允许覆盖已存在的 notes-<ts>.md；仍需逐个二次确认")
    args = ap.parse_args()
    for ts in args.ts_list:
        try:
            rebuild(ts, force=args.force)
        except (OSError, ValueError) as exc:
            print(f"{ts}: 失败——{exc}")
