#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 recordings/transcript-*.md 重建被误删的 notes-*.md。
卡片用本地词典对转写重新匹配（时间戳沿用转写行的时间）。
用法：.venv/bin/python rebuild_notes.py 20261014-210229 …（transcript 时间戳后缀列表）"""
import datetime
import re
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
from companion import (BASE as _B, CardBox, GLOSSARY, _key_hit,
                       load_glossary)  # noqa: E402

REC = BASE / "recordings"
NOTES = BASE / "notes"


def rebuild(ts):
    src = REC / f"transcript-{ts}.md"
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
    box = CardBox(0)                       # 重建场景不做冷却
    cards, seq = [], [0]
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
                    seq[0] += 1
                    cards.append({"id": seq[0], "term": g["zh"], "cat": g["cat"],
                                  "ex": g["ex"], "why": "", "src": "glossary",
                                  "t": "%02d:%02d" % (t // 60, t % 60),
                                  "context": text[:160]})
                    box.last[k] = 1e18     # 同概念只记首现
                    break
    when = datetime.datetime.strptime(ts, "%Y%m%d-%H%M%S")
    out = NOTES / f"notes-{ts}.md"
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


if __name__ == "__main__":
    for ts in sys.argv[1:]:
        rebuild(ts)
