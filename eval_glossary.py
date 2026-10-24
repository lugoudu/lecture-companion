#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""词典覆盖测评：TTS 模拟各讲语汇 → 文件模式端到端 → 统计术语命中/漏网。
用法：.venv/bin/python eval_glossary.py [--regen]  （--regen 用于补词条后复测）

卡片来源：文件模式落盘的 sessions/*.json 里 STATE.d['cards'] 的 term 字段
（主程序 stdout 已不打印卡片行）。真实 sessions/notes/recordings 不是测试
材料：跑前快照、跑后只读并清理本轮新增文件，既有文件一律不动。
"""
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
TMP = Path("/tmp/lc_eval")
TMP.mkdir(exist_ok=True)

# 测评可能写入的真实数据目录与文件型（差集清理只删本轮新增）
DATA_GLOBS = (("sessions", "*.json"), ("notes", "notes-*.md"), ("recordings", "transcript-*.md"))

# 每段一段课堂口语，keys=应命中卡片的 glossary 词条（zh 或 en 别名）
CLIPS = {
    "RLHF": {
        "text": "下面我们讲RLHF。先用监督微调SFT打底，然后训练奖励模型，人类对回答做排序，"
                "Bradley-Terry模型把偏好变成可训练的分数，再用PPO做强化学习，"
                "KL惩罚拴住参考模型防止跑偏，还要防奖励作弊。DPO直接从偏好对优化，省掉奖励模型。",
        "keys": ["RLHF", "监督微调", "奖励模型", "Bradley-Terry", "PPO", "KL惩罚", "奖励作弊", "DPO"],
    },
    "RLVR": {
        "text": "这一节讲RLVR，用可验证奖励训练推理模型。数学题对错自动判分。"
                "GRPO对同一道题采样一组答案，组内平均当基线。Dr.GRPO修正了长度偏差。"
                "PRM给推理每一步打分，ORM只看最终结果。R1-Zero纯规则奖励跑出顿悟时刻，"
                "冷启动用一小批长思维链数据做SFT。",
        "keys": ["RLVR", "推理模型", "GRPO", "Dr.GRPO", "过程奖励模型", "ORM",
                 "R1-Zero", "规则奖励", "冷启动"],
    },
    "VLM": {
        "text": "视觉语言模型。ViT把图像切成patch当词用。CLIP在四亿图文对上做对比学习。"
                "MAE遮住百分之七十五的patch再重建。CogVLM用视觉专家做深度融合，"
                "视觉投影层把图像对齐到词向量空间。动态分辨率按原图大小切块。"
                "语音那边用Whisper-VQ提取语音token，流匹配还原波形。",
        "keys": ["ViT", "patch", "CLIP", "对比学习", "MAE", "CogVLM", "视觉投影层",
                 "动态分辨率", "语音token", "流匹配"],
    },
    "AgenticRL": {
        "text": "智能体时代。Agent等于LLM加记忆加规划加工具使用。"
                "工具学习就是教模型选对工具、用对参数。函数调用让模型输出工具名和参数。"
                "行为克隆直接模仿专家轨迹。多轮行动最后才拿奖励，信用分配是核心难题。"
                "AutoGLM在手机上点按滑动，UI-Tars纯看屏幕像素操作电脑，"
                "DeepResearch多轮搜索产出研究报告。",
        "keys": ["智能体", "函数调用", "工具学习", "行为克隆", "信用分配",
                 "AutoGLM", "UI-Tars", "DeepResearch"],
    },
}


def tts(name, text):
    # 文件名带文本哈希：口播文本一改自动重录，不吃旧缓存
    wav = TMP / f"{name}-{hashlib.md5(text.encode()).hexdigest()[:8]}.wav"
    if not wav.exists():
        aiff = TMP / f"{name}.aiff"
        subprocess.run(["say", "-v", "Tingting", text, "-o", str(aiff)], check=True)
        subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1",
                        str(aiff), str(wav)], check=True)
        aiff.unlink()
    return wav


def data_snapshot(root=None):
    """跑前快照数据目录，供跑后差集识别本轮新增文件。"""
    root = Path(root or BASE)
    snap = {}
    for sub, pattern in DATA_GLOBS:
        folder = root / sub
        snap[(sub, pattern)] = set(folder.glob(pattern)) if folder.is_dir() else set()
    return snap


def new_files(snapshot, sub, pattern, root=None):
    """本轮新增的文件 = 当前目录内容 − 跑前快照。"""
    root = Path(root or BASE)
    folder = root / sub
    return set(folder.glob(pattern)) - snapshot[(sub, pattern)] if folder.is_dir() else set()


def cards_from_sessions(snapshot, root=None):
    """从本轮新增的 session JSON 里读概念卡 term。"""
    terms = []
    for p in sorted(new_files(snapshot, "sessions", "*.json", root)):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            print("警告：跳过无法解析的 session 文件 %s" % p.name, file=sys.stderr)
            continue
        terms += [c["term"] for c in data.get("cards", []) if c.get("term")]
    return terms


def cleanup_new(snapshot, root=None):
    """只删除本轮测评新增的测试产物，既有真实课堂数据一律不动。"""
    removed = []
    for sub, pattern in DATA_GLOBS:
        for p in sorted(new_files(snapshot, sub, pattern, root)):
            try:
                p.unlink()
                removed.append(p)
            except OSError:
                pass
    return removed


def run_asr(wav):
    """文件模式跑识别，卡片从本轮落盘的 session JSON 读取并清理本轮产物。"""
    snap = data_snapshot()
    try:
        r = subprocess.run(
            [str(BASE / ".venv/bin/python"), str(BASE / "companion.py"),
             "--source", "file", "--file", str(wav), "--no-llm"],
            capture_output=True, text=True, timeout=600, cwd=BASE)
        if r.returncode != 0:
            raise RuntimeError("companion 文件模式退出码 %s：%s"
                               % (r.returncode, r.stderr.strip()[-200:]))
        return cards_from_sessions(snap)
    finally:
        cleanup_new(snap)


def norm(s):
    return re.sub(r"[\s\-–]+", "", s).lower()


def score(cards, keys, canonical):
    """卡片 term 列表对预期 keys 的命中统计（键先映射到词典规范名再比对）。"""
    card_set = {norm(c) for c in cards}
    hit, miss = [], []
    for k in keys:
        ck = canonical.get(norm(k), norm(k))   # 键 → 规范名
        (hit if any(ck in c or c in ck for c in card_set) else miss).append(k)
    return hit, miss


def glossary():
    return json.loads((BASE / "glossary.json").read_text(encoding="utf-8"))["concepts"]


def main():
    items = glossary()
    # 预期键 → 词典规范名（卡片显示的是 zh 名，比对必须对到规范名）
    canonical = {}
    for it in items:
        for k in [it["zh"]] + it["en"]:
            canonical.setdefault(norm(k), norm(it["zh"]))
    total_hit = total_miss = 0
    report = {}
    for name, spec in CLIPS.items():
        wav = tts(name, spec["text"])
        cards = run_asr(wav)
        hit, miss = score(cards, spec["keys"], canonical)
        total_hit += len(hit)
        total_miss += len(miss)
        report[name] = (len(spec["keys"]), hit, miss)
        print(f"[{name}] 预期 {len(spec['keys'])}｜命中 {len(hit)}｜漏 {len(miss)}"
              + (f"　漏网：{'、'.join(miss)}" if miss else ""))
    print(f"\n合计：命中 {total_hit}，漏 {total_miss}，"
          f"覆盖率 {total_hit / (total_hit + total_miss) * 100:.0f}%")
    (TMP / "report.json").write_text(
        json.dumps({k: {"expect": v[0], "hit": v[1], "miss": v[2]}
                    for k, v in report.items()}, ensure_ascii=False, indent=2),
        encoding="utf-8")


if __name__ == "__main__":
    main()
