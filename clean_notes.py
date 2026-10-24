#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""清理课堂笔记逐字稿：去语气词/杂音、合并碎句、修正常见 ASR 专有名词错误。

用法：
  python clean_notes.py                 # 自动整理 notes/ 下所有未处理的 notes-*.md
  python clean_notes.py 20261014        # 只整理文件名含该日期前缀的
  python clean_notes.py notes-20261014-210010.md
输出：与源文件同目录的 <源名>-整理.md（概念速查 + 清理逐字稿 + 原有 AI 总结）。"""
import argparse
import re
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
NOTES = BASE / "notes"

# ---- 专有名词/常见误听修正（有序：先长后短，先具体后一般） -----------------
P = [
    # 完整短语（先于单词替换）
    (r'叫 jacob，就 Devon Devon 呃 J COV', '叫 Jacob Devlin'),
    (r'Jason Wei 士达特茅斯', 'Jason Wei（达特茅斯）'),
    (r'叫 scale for 这个 Neural language model', '叫 Scaling Laws for Neural Language Models'),
    (r'开盘这篇文章', 'Kaplan 这篇文章'),
    (r'从希尔到', '从 Chinchilla 到'),
    (r'请现在零点五', 'Chinchilla 零点五'),
    (r'切下到后来', 'Chinchilla 到后来'),
    (r'Sum 奥特曼', 'Sam Altman'),
    (r'当了哈利', '上了 guardrails'),
    (r'搭哈尼斯', '搭 guardrails'),
    (r'让他回单', '让他回答'),
    (r'permanent 做 future', 'prompt 做 few-shot'),
    (r'check checkpoint', 'checkpoint'),
    (r'word tool app', 'Word2Vec'),
    (r'word to work', 'Word2Vec'),
    (r'self repetition', 'self-attention'),
    (r'mark head attention', 'multi-head attention'),
    (r'mult head appeach', 'multi-head attention'),
    (r'multi rotion', 'multi-head attention'),
    (r'mark attention', 'mask attention'),
    (r'dot productive', 'dot-product'),
    (r'press embedding', 'position embedding'),
    (r'position budding', 'positional encoding'),
    (r'fade forward', 'feed-forward'),
    (r'bug table', 'budget'),
    (r'到不了地板上', '到不了地板熵'),
    (r'它的落实', '它的 loss'), (r'落实就越低', 'loss 就越低'),
    (r'落实比较低', 'loss 比较低'), (r'落实没到那个最低点', 'loss 没到那个最低点'),
    (r'落实什么样的', 'loss 什么样的'),
    (r'就是 JOM G O M', '就是 GLM'), (r'JOM G O M', 'GLM'),
    (r'scanning 就是 trading', 'scaling 就是 training'),
    (r'DeepSeek 4.1', 'DeepSeek 4.1'),
    (r'deep 上是', 'DeepSeek 是'),
    (r'千万二点四', '千问 2.4'),
    (r'包括千万', '包括千问'),
    (r'七七百七七百七百五十 B', '七百五十 B'),
    (r'就是十币', '就是十 B'),
    (r'计算八级', '计算八倍'), (r'总八节', '总倍数'), (r'八级的去扔', '八倍的去扔'),
    (r'G P T B E', 'GPT、BERT'),
    (r'一阶西瓜', '一斤西瓜'),
    (r'训话的', '训崩的'),
    (r'至 十年最佳论文', '十年最佳论文'),
    # 英文缩写与误听
    (r'Chat ?G ?P ?T', 'ChatGPT'),
    (r'G ?P ?T ?六', 'GPT-6'), (r'G ?P ?T ?五', 'GPT-5'), (r'G ?P ?T ?四', 'GPT-4'),
    (r'G ?P ?T ?三', 'GPT-3'), (r'G ?P ?T ?two', 'GPT-2'), (r'G ?P ?T ?one', 'GPT-1'),
    (r'G ?P ?五', 'GPT-5'), (r'G ?P ?四', 'GPT-4'), (r'G ?P ?三', 'GPT-3'),
    (r'\bG ?B ?四(?![A-Za-z])', 'GPT-4'), (r'\bG ?B ?T\b', 'GPT'), (r'\bGVT\b', 'GPT'),
    (r'\bD ?P ?T\b', 'GPT'), (r'\bGPTY\b', 'GPT'), (r'\bG five\b', 'GPT-5'),
    (r'(?<![A-Za-z])G ?P ?T(?![A-Za-z])', 'GPT'),
    (r'(?<![A-Za-z])O ?P ?I(?![A-Za-z])', 'OpenAI'), (r'(?<![A-Za-z])O ?A ?I(?![A-Za-z])', 'OpenAI'),
    (r'(?<![A-Za-z])O ?V ?I(?![A-Za-z])', 'OpenAI'), (r'(?<![A-Za-z])O ?I(?![A-Za-z])', 'OpenAI'),
    (r'\bOpen I\b', 'OpenAI'), (r'\bOKI\b', 'OpenAI'),
    (r'(?<![A-Za-z])R ?N(?![A-Za-z])', 'RNN'),
    (r'\bdeepsick\b', 'DeepSeek'), (r'\bdeep sick\b', 'DeepSeek'), (r'\bdeep sea\b', 'DeepSeek'),
    (r'\bdeep sear\b', 'DeepSeek'), (r'\bdeepseat\b', 'DeepSeek'), (r'\bDPC\b', 'DeepSeek'),
    (r'\bdipstick\b', 'DeepSeek'), (r'\bM ?H ?C\b', 'MLA'), (r'\bKVC\b', 'KV cache'),
    (r'QV cache', 'KV cache'), (r'Q cache', 'KV cache'), (r'tablecache', 'KV cache'),
    (r'\bG ?O ?M\b', 'GLM'), (r'\bJOM\b', 'GLM'), (r'\bG ?O ?N\b', 'GLM'),
    (r'\bG ?M ?N\b', 'GLM'), (r'\bG ?M\b', 'GLM'),
    (r'\bJFDN\b', 'Jeff Dean'), (r'\bJFDM\b', 'Jeff Dean'), (r'\bJFD\b', 'Jeff Dean'),
    (r'\bJ ?M\b', 'Gemini'), (r'\bGermany\b', 'Gemini'),
    (r'\bRedfort\b', 'Radford'), (r'\bRedford\b', 'Radford'), (r'\bRiderport\b', 'Radford'),
    (r'\bRod\b', 'Radford'),
    (r'(?<![A-Za-z])GD ?三', 'GPT-3'), (r'(?<![A-Za-z])GD ?四', 'GPT-4'),
    # scaling 家族
    (r'\bscanning road\b', 'scaling law'), (r'\bscan road\b', 'scaling law'),
    (r'\bskin road\b', 'scaling law'), (r'\bscam load\b', 'scaling law'),
    (r'\bscanning load\b', 'scaling law'), (r'\bscanning law\b', 'scaling law'),
    (r'\bscan law\b', 'scaling law'), (r'\bscanning mode\b', 'scaling law'),
    (r'\bsched home\b', 'scaling'), (r'\bschemeload\b', 'scaling law'),
    (r'\bSincela\b', 'scaling law'), (r'\bscanner\b', 'scaling law'),
    (r'\bskinner\b', 'scaling'), (r'\bscanning\b', 'scaling'), (r'\bscanny\b', 'scaling'),
    (r'\bscanning up\b', 'scaling up'), (r'\bskin up\b', 'scale up'),
    (r'\bscanup\b', 'scale up'), (r'\bscan up\b', 'scale up'),
    (r'\bstealing\b', 'scaling'), (r'\bskating\b', 'scaling'),
    (r'scan 性质', 'scaling 性质'),
    (r'布尔奇', 'BERT'), (r'\binsign\b', 'insight'), (r'大陌生', '大模型'),
    (r'\bemergentability\b', 'emergent ability'), (r'\bemergencing\b', 'emergence'),
    (r'第二天 Fisher', '第二篇 Schaeffer'),
    # Kaplan / Chinchilla / Llama / 论文人名
    (r'\bCapline\b', 'Kaplan'), (r'\btop line\b', 'Kaplan'), (r'\btupling\b', 'Kaplan'),
    (r'\bCarbon\b', 'Kaplan'), (r'\bcarbon\b', 'Kaplan'), (r'\bCarter\b', 'Kaplan'),
    (r'卡夫兰', '卡普兰'),
    (r'请希腊', 'Chinchilla'), (r'前希腊', 'Chinchilla'), (r'信希腊', 'Chinchilla'),
    (r'琴希腊', 'Chinchilla'), (r'请希拉', 'Chinchilla'), (r'氢希腊', 'Chinchilla'),
    (r'亲希腊', 'Chinchilla'), (r'请切了', 'Chinchilla'), (r'清晰了的', 'Chinchilla'),
    (r'\bLAMA\b', 'Llama'), (r'\blama\b', 'Llama'), (r'\blamb\b', 'Llama'),
    (r'\b拉姆达\b', 'Llama'), (r'\b拉玛\b', 'Llama'), (r'拉满七句', 'Llama 七 B'),
    (r'\bLinda 数\b', 'Llama'),
    (r'\bjson json 为\b', 'Jason Wei'), (r'\bJSON 维\b', 'Jason Wei'), (r'杰森维', 'Jason Wei'),
    (r'\b接受雷\b', 'Jason Wei'), (r'\bthe quin\b', 'LeCun'),
    (r'\bsafare\b', 'Schaeffer'), (r'\bsefire\b', 'Schaeffer'),
    (r'\bdeep manager\b', 'DeepMind'),
    # 训练口语高频误听（2026-10-14 课）
    (r'\brunning rate\b', 'learning rate'),
    (r'\bbyte size\b', 'batch size'), (r'\bbuy size\b', 'batch size'),
    (r'八阶段', 'batch size'),
    (r'Yellow 坤', '杨立昆（LeCun）'), (r'烟乐坤', '杨立昆'), (r'冷昆', '杨立昆'),
    (r'疾困', '杨立昆'),
    (r'图脸奖', '图灵奖'), (r'田园栋', '田渊栋'),
    (r'达图谋士', '达特茅斯'),
    (r'\bCrabster\b', 'Character.AI'), (r'\bCrabil\b', 'Character.AI'),
    (r'character 点 L E R', 'Character.AI'),
    (r'\bmina\b', 'Meena'), (r'小兵', '小冰'),
    (r'\bPaul 模型\b', 'PaLM 模型'), (r'(?<![A-Za-z])P ?A ?L ?M(?![A-Za-z])', 'PaLM'),
    (r'URLIPS', 'NeurIPS'), (r'Neural IPS', 'NeurIPS'), (r'(?<![A-Za-z])U ?I ?P ?S(?![A-Za-z])', 'NeurIPS'),
    (r'\bbasic paper\b', 'best paper'),
    # 模型名
    (r'\bbirthy\b', 'BERT'), (r'\bbirth\b', 'BERT'), (r'\bbird\b', 'BERT'),
    (r'\bbirthe\b', 'BERT'), (r'\bbirch\b', 'BERT'), (r'\bbear\b', 'BERT'),
    (r'\bBert\b', 'BERT'), (r'\bbert\b', 'BERT'),
    (r'\bdetaberta\b', 'DeBERTa'), (r'\brobot\b', 'RoBERTa'), (r'\belectra\b', 'ELECTRA'),
    (r'\belabor\b', 'ELECTRA'), (r'\bearning\b', 'ERNIE'),
    (r'\bearly\b', 'ERNIE'),
    (r'\bscaling road\b', 'scaling law'),
    (r'\bT ?five\b', 'T5'),
    (r'nexton token', 'next token'), (r'next to competition', 'next token prediction'),
    (r'\bautoressive\b', 'autoregressive'), (r'\bAuto aggressive\b', 'autoregressive'),
    (r'\bmaster\b', 'mask'),
    (r'nexus sentence prediction', 'next sentence prediction'),
    (r'next day sentence prediction', 'next sentence prediction'),
    (r'\bfind to\b', 'fine-tune'), (r'\bfine to\b', 'fine-tune'), (r'\bfind two\b', 'fine-tune'),
    (r'\bfin two\b', 'fine-tune'), (r'\bfind que\b', 'fine-tune'), (r'\bFintune\b', 'fine-tune'),
    (r'\bview short\b', 'few-shot'), (r'\by short\b', 'few-shot'), (r'\bzero short\b', 'zero-shot'),
    (r'\bZero sort\b', 'Zero-shot'), (r'\bone short\b', 'one-shot'),
    (r'\bunsuperized\b', 'unsupervised'), (r'\bunsuppres\b', 'unsupervised'),
    (r'\bunsurprise\b', 'unsupervised'), (r'\bunsup learning\b', 'unsupervised learning'),
    (r'\bsemi super learning\b', 'semi-supervised learning'),
    (r'\bX ?L ?net\b', 'XLNet'),
    (r'\bcloud\b', 'Claude'), (r'\bCloud\b', 'Claude'),
    (r'word2vec', 'Word2Vec'),
    (r'\bself repetition\b', 'self-attention'), (r'\bretention\b', 'attention'),
    (r'\bEyden log\b', 'LayerNorm'), (r'\bresonate\b', 'ResNet'),
    (r'\bBahala\b', 'Bahdanau'),
    (r'\bself flash\b', 'self-flash'),
    (r'\bcompare use\b', 'computer use'),
    (r'\btocker body\b', 'pretraining'), (r'对于 pression 来讲', '对于 pretraining 来讲'),
    (r'\bposit trading\b', 'post-training'), (r'\bscanny\b', 'scaling'),
    (r'是个 longer task', '是个 long-horizon task'), (r'长横任务', '长程任务'), (r'先长横', '先长程'),
    (r'自制系统', '自治系统'), (r'外键', '外界'), (r'往 AJ\b', '往 agent'),
    (r'脱扩', 'tool use'), (r'做了拓扑', '做了 tool use'), (r'光破获', '光 tool use'),
    (r'击中模型', '基座模型'), (r'机座', '基座'),
    (r'唯心一言', '文心一言'),
    (r'\btransform\b', 'transformer'),
    # 中文误听
    (r'外因模型', '万亿模型'), (r'万一模', '万亿'), (r'万语模型', '万亿模型'),
    (r'迁移模型', '千亿模型'), (r'千页', '千亿'), (r'一百页', '一百亿'),
    (r'一千三百页', '一千三百亿'),
    (r'渲染', '训练'),
    (r'迅崩', '训崩'), (r'讯崩', '训崩'), (r'迅出', '训出'), (r'迅超大', '训超大'),
    (r'俊大模型', '训大模型'),
    (r'地板商', '地板熵'), (r'最低的商', '最低的熵'), (r'信息商', '信息熵'),
    (r'引向量', '隐向量'), (r'影向量', '隐向量'), (r'影像链学习', '隐向量学习'),
    (r'残插', '残差'), (r'长插', '残差'),
    (r'包装病', '包虫病'), (r'包重病', '包虫病'), (r'包容病', '包虫病'), (r'包送病', '包虫病'),
    (r'泽林', '杨植麟'),
    (r'哈萨比试', '哈萨比斯'),
    (r'二二零二三年', '二零二三年'),
]
CORRECTIONS = [(re.compile(p, re.I), r) for p, r in P]

FILLERS = list('呃嗯哦噢喔唉哎诶啊呀嘛呢')
STUTTER = re.compile(r'(?<![\u4e00-\u9fff])(这个|那个|就是|我们|你们|大家|其实|然后|反正|但是|所以)(?: )?\1(?![\u4e00-\u9fff])')
# 分钟不限位数（100 分钟起 fmt_elapsed 输出三位分钟），秒仍两位；与 CARD_RE 的 \d+ 对齐。
SEG_RE = re.compile(r'^\*\*\[(\d+):(\d{2})\]\*\*\s?(.*)$')
CARD_RE = re.compile(r'^### (.+?)　`(.+?)`　(\d+:\d+)\s*$')


def clean_text(t):
    t = STUTTER.sub(r'\1', t)
    t = STUTTER.sub(r'\1', t)  # 三连叠词
    for pat, rep in CORRECTIONS:
        t = pat.sub(rep, t)
    for f in FILLERS:
        t = t.replace(f, '')
    t = re.sub(r'\s+([，。？！；、])', r'\1', t)
    t = re.sub(r'([，、；])\s*[，、；]+', r'\1', t)
    t = re.sub(r'([。？！])\s*[，、；]+', r'\1', t)
    t = re.sub(r'([，。？！；：、]) ', r'\1', t)
    t = re.sub(r' +', ' ', t).strip()
    t = t.lstrip('，。；、？！ ')
    return t


def parse(path):
    segs, cards, mode = [], [], None
    ai_summary = []
    for line in path.read_text(encoding='utf-8').splitlines():
        if line.startswith('## AI 课后总结'):
            mode = 'a'; continue
        if line.startswith('## 概念卡片'):
            mode = 'c'; continue
        if line.startswith('## 逐字稿'):
            mode = 's'; continue
        if mode == 'a':
            ai_summary.append(line); continue
        m = CARD_RE.match(line)
        if mode == 'c' and m:
            cards.append((m.group(1), m.group(2))); continue
        m = SEG_RE.match(line)
        if mode == 's' and m:
            t = clean_text(m.group(3))
            if t and re.search(r'[\u4e00-\u9fffA-Za-z0-9]', t):
                segs.append((int(m.group(1)) * 60 + int(m.group(2)), t))
    return segs, cards, '\n'.join(ai_summary).strip()


def merge_paras(segs, min_len=160, max_len=400, gap=60):
    paras, buf, buf_t = [], '', None
    for ts, t in segs:
        if buf and (ts - buf_t > gap):
            paras.append((buf_t, buf.strip())); buf, buf_t = '', None
        if not buf:
            buf_t = ts
            t = t.lstrip('，。；、？！ ')
            if not t:
                continue
        buf += t + ' '
        if len(buf) >= min_len and buf.rstrip()[-1:] in '。？！':
            paras.append((buf_t, buf.strip())); buf, buf_t = '', None
        elif len(buf) >= max_len:
            paras.append((buf_t, buf.strip())); buf, buf_t = '', None
    if buf.strip():
        paras.append((buf_t, buf.strip()))
    return paras


def cards_section(cards, n_raw):
    seen, groups = set(), {}
    for term, cat in cards:
        if term in seen:
            continue
        seen.add(term)
        groups.setdefault(cat, []).append(term)
    lines = ['## 概念速查（本节词典命中 %d 张，去重 %d 个概念）\n' % (n_raw, len(seen))]
    for cat in sorted(groups):
        lines.append('- **%s**：%s' % (cat, '、'.join(groups[cat])))
    return '\n'.join(lines) + '\n'


def ts_fmt(s):
    return '%02d:%02d' % (s // 60, s % 60)


def process(src):
    """整理单个笔记，输出同目录 <源名>-整理.md；返回 (碎段数, 段落数, 字数)。"""
    segs, cards, ai_summary = parse(src)
    raw_segs = len(segs)
    paras = merge_paras(segs)
    body = ['## 逐字稿（已清理）\n']
    for ts, p in paras:
        body.append('**[%s]** %s\n' % (ts_fmt(ts), p))
    parts = []
    if ai_summary:
        parts.append('## AI 课后总结（原始记录）\n\n' + ai_summary + '\n')
    parts.append(cards_section(cards, len(cards)) if cards
                 else '## 概念速查\n\n（本段无词典命中）\n')
    parts.append('\n'.join(body))
    dst = src.with_name(src.stem + '-整理.md')
    dst.write_text('\n'.join(parts), encoding='utf-8')
    chars = sum(len(p) for _, p in paras)
    print('%s -> %s' % (src.name, dst.name))
    print('  碎段 %d -> 段落 %d，清理后约 %d 字，卡片 %d 张%s'
          % (raw_segs, len(paras), chars, len(cards),
             '，含 AI 总结' if ai_summary else ''))
    return raw_segs, len(paras), chars


def pick_targets(args):
    """无参数＝全部未整理的 notes-*.md；参数＝文件名/日期前缀过滤。"""
    done = {p.stem.replace('-整理', '') for p in NOTES.glob('*-整理.md')}
    out = []
    for p in sorted(NOTES.glob('notes-*.md')):
        if p.stem.endswith('-整理'):        # 整理产物本身不再入库
            continue
        if p.stem in done:
            continue
        if args and not any(a in p.name for a in args):
            continue
        out.append(p)
    return out


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description='课堂笔记自动整理')
    ap.add_argument('targets', nargs='*', help='日期前缀或文件名；缺省＝全部未整理笔记')
    args = ap.parse_args()
    files = pick_targets(args.targets)
    if not files:
        sys.exit('没有匹配的未整理笔记（已整理的会自动跳过）')
    for f in files:
        process(f)
