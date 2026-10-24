#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""只读列出无 sessions 记录对应的孤儿录音/转写/笔记，可选分家族确认删除。

默认只打印清单，绝不删除。删除必须同时给 --apply --ts <家族键>，
并逐文件交互确认（答 n、EOF 或 Ctrl-C 即跳过该文件）。

家族（同一节课的 wav/transcript/notes）按时间戳聚类：
- 核心锚点 = wav 与 transcript 的时间戳（同一节课内二者相同或相差极小）；
  同一天内相邻核心间隔超过 CORE_GAP_SECONDS（5 分钟）视为不同课。
  依据实测：2026-10-15 同一小时三节课（10:00/10:15/10:37）核心间隔 ≥5.5 分钟，
  2026-10-21 同小时两节（11:31/11:39）间隔 13 分钟，均不会被并族。
- notes 时间戳存在旧课秒级漂移（实测 ≤18 秒），向最近的同日核心配对，
  距离超过 NOTES_ATTACH_SECONDS（90 秒）才独立成族。

分类：
- tracked：族内有 sessions/<ts>.json 对应记录（不在孤儿清单）。
- broken：族内只有录音文件且全部为空壳/超短头文件（duration 0 或 <5 秒）。
- legacy：无 session 记录但族内有 notes 或 transcript（有文字内容，默认保护，
  不计入“可删候选”合计，删除时仍需显式 --ts）。
- orphan：无 session 记录、只有录音文件的族。

用法：
  python3 scripts/prune_orphans.py [--data-dir DIR] [--json]
  python3 scripts/prune_orphans.py --apply --ts 20261015-101510 [--data-dir DIR]
"""
import argparse
import datetime
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from recording_access import duration  # noqa: E402  只读探测，不触真实数据目录

CORE_GAP_SECONDS = 300    # 同日相邻核心（wav/transcript）超过该间隔＝不同课
NOTES_ATTACH_SECONDS = 90  # notes 漂移配对窗口；实测旧课漂移 ≤18 秒
BROKEN_SECONDS = 5        # duration 0 或 <5 秒的 wav 视为空壳/坏头文件

WAV_RE = re.compile(r'^lecture-(\d{8}-\d{6}(?:-\d{6})?)(?:-part\d+)?\.wav$')
TRANSCRIPT_RE = re.compile(r'^transcript-(\d{8}-\d{6}(?:-\d{6})?)\.md$')
NOTES_RE = re.compile(r'^notes-(\d{8}-\d{6}(?:-\d{6})?)\.md$')


def parse_ts(ts):
    for fmt in ('%Y%m%d-%H%M%S', '%Y%m%d-%H%M%S-%f'):
        try:
            return datetime.datetime.strptime(ts, fmt)
        except ValueError:
            continue
    return None


def _collect(directory, pattern, kind):
    out = []
    if not directory.is_dir():
        return out
    for path in sorted(directory.iterdir()):
        if not path.is_file():
            continue
        match = pattern.match(path.name)
        if not match:
            continue
        dt = parse_ts(match.group(1))
        if dt is None:
            continue
        out.append({'ts': match.group(1), 'dt': dt, 'path': path, 'kind': kind,
                    'bytes': path.stat().st_size})
    return out


def build_report(data_dir):
    """扫描 data_dir，返回 {'families': [...], 'totals': {...}}；只读，绝不删除。"""
    data_dir = Path(data_dir)
    wavs = _collect(data_dir / 'recordings', WAV_RE, 'wav')
    transcripts = _collect(data_dir / 'recordings', TRANSCRIPT_RE, 'transcript')
    # notes-<ts>-整理.md / -重建.md 是衍生文件，不作为独立家族锚点。
    notes = [item for item in _collect(data_dir / 'notes', NOTES_RE, 'notes')
             if not item['path'].stem.endswith(('-整理', '-重建'))]
    session_stems = {p.stem for p in (data_dir / 'sessions').glob('*.json')} \
        if (data_dir / 'sessions').is_dir() else set()

    # 1) 核心（wav+transcript）去重后按时间分族。
    cores = {}
    for item in wavs + transcripts:
        cores.setdefault(item['ts'], {'ts': item['ts'], 'dt': item['dt'], 'members': []})
    groups, current = [], None
    for ts in sorted(cores, key=lambda t: cores[t]['dt']):
        core = cores[ts]
        if current and core['dt'].date() == current['dt'] and \
                (core['dt'] - current['dt']).total_seconds() <= CORE_GAP_SECONDS:
            current['ts_list'].append(ts)
            current['dt'] = core['dt']  # 组内最新核心，供下一邻比较
        else:
            current = {'ts_list': [ts], 'dt': core['dt']}
            groups.append(current)

    # 2) notes 向最近同日核心配对（≤NOTES_ATTACH_SECONDS），配不上自成一族。
    leftovers = []
    for item in notes:
        best, best_delta = None, None
        for group in groups:
            for ts in group['ts_list']:
                core_dt = cores[ts]['dt']
                if core_dt.date() != item['dt'].date():
                    continue
                delta = abs((core_dt - item['dt']).total_seconds())
                if best_delta is None or delta < best_delta:
                    best, best_delta = group, delta
        if best is not None and best_delta <= NOTES_ATTACH_SECONDS:
            best.setdefault('notes', []).append(item)
        else:
            leftovers.append(item)

    families = []
    for group in groups:
        ts_list = group['ts_list']
        files = [item for item in wavs + transcripts if item['ts'] in set(ts_list)]
        files += group.get('notes', [])
        families.append(_family(sorted(ts_list)[0], files, session_stems))
    for item in leftovers:
        families.append(_family(item['ts'], [item], session_stems))
    families.sort(key=lambda f: f['key'])

    totals = {'tracked': 0, 'tracked_bytes': 0}
    for family in families:
        if family['kind'] == 'tracked':
            totals['tracked'] += 1
            totals['tracked_bytes'] += family['bytes']
        else:
            totals[family['kind']] = totals.get(family['kind'], 0) + 1
            totals[family['kind'] + '_bytes'] = totals.get(family['kind'] + '_bytes', 0) + family['bytes']
    return {'families': families, 'totals': totals}


def _family(key, files, session_stems):
    tracked = any(key == stem or key.startswith(stem) or stem.startswith(key)
                  for stem in session_stems)
    wavs = [f for f in files if f['kind'] == 'wav']
    broken_wavs = [f for f in wavs
                   if f['path'].stat().st_size == 0 or duration(f['path']) < BROKEN_SECONDS]
    for item in files:
        item['broken'] = item in broken_wavs
    has_text = any(f['kind'] in ('notes', 'transcript') for f in files)
    if tracked:
        kind = 'tracked'
    elif not has_text and wavs and len(broken_wavs) == len(wavs):
        kind = 'broken'
    elif has_text:
        kind = 'legacy'
    else:
        kind = 'orphan'
    return {
        'key': key,
        'kind': kind,
        'bytes': sum(f['bytes'] for f in files),
        'files': [{'rel': str(f['path']), 'kind': f['kind'], 'bytes': f['bytes'],
                   'broken': f['broken']} for f in files],
    }


def _ask(prompt):
    try:
        return input(prompt).strip().lower() in ('y', 'yes')
    except (EOFError, KeyboardInterrupt):
        return False


def _human(size):
    value = float(size)
    for unit in ('B', 'KB', 'MB', 'GB'):
        if value < 1024 or unit == 'GB':
            return ('%.0f %s' if unit == 'B' else '%.1f %s') % (value, unit)
        value /= 1024


def print_report(report):
    totals = report['totals']
    deletable = totals.get('orphan_bytes', 0) + totals.get('broken_bytes', 0)
    for family in report['families']:
        if family['kind'] == 'tracked':
            continue
        print('[%-6s] %s  %s' % (family['kind'], family['key'], _human(family['bytes'])))
        for item in family['files']:
            note = '  [broken 空壳/超短]' if item['broken'] else ''
            print('    %-58s %10s  %s%s' % (item['rel'], '%d B' % item['bytes'], item['kind'], note))
    print()
    print('孤儿（orphan）%d 族 / %s；空壳（broken）%d 族 / %s；'
          '旧课（legacy，有笔记或转写，默认保留）%d 族 / %s；在档（tracked）%d 族 / %s。'
          % (totals.get('orphan', 0), _human(totals.get('orphan_bytes', 0)),
             totals.get('broken', 0), _human(totals.get('broken_bytes', 0)),
             totals.get('legacy', 0), _human(totals.get('legacy_bytes', 0)),
             totals.get('tracked', 0), _human(totals.get('tracked_bytes', 0))))
    print('可删候选（orphan+broken）合计 %s。删除需逐家族确认：'
          '--apply --ts <家族键>。' % _human(deletable))


def apply_family(report, ts, confirm):
    family = next((f for f in report['families'] if f['key'] == ts), None)
    if family is None:
        print('没有找到家族键 %s；请先运行清单模式并复制准确的家族键。' % ts)
        return 1
    if family['kind'] == 'tracked':
        print('%s 仍有 sessions 记录，请先在应用的历史课堂里删除该课。' % ts)
        return 1
    removed, kept = 0, []
    for item in family['files']:
        path = Path(item['rel'])
        if not path.is_file():
            print('  跳过（不存在）：%s' % path)
            continue
        if confirm('删除 %s（%s）？[y/N] ' % (path, _human(item['bytes']))):
            try:
                path.unlink()
                removed += 1
                print('  已删除：%s' % path)
            except OSError as exc:
                print('  删除失败：%s（%s）' % (path, exc))
                kept.append(path)
        else:
            kept.append(path)
    print('完成：删除 %d 个文件，保留 %d 个。' % (removed, len(kept)))
    return 0


def main(argv=None, confirm=None):
    confirm = confirm or _ask
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--data-dir', type=Path, default=ROOT,
                        help='数据目录（含 recordings/notes/sessions）；默认项目根')
    parser.add_argument('--apply', action='store_true', help='进入删除模式（必须同时给 --ts）')
    parser.add_argument('--ts', help='要删除的家族键，来自清单输出的 [xx] 后第一列')
    parser.add_argument('--json', action='store_true', help='以 JSON 输出清单')
    args = parser.parse_args(argv)
    if args.apply and not args.ts:
        parser.error('--apply 必须与 --ts <家族键> 一起使用；不提供时本工具只读不删。')
    report = build_report(args.data_dir)
    if args.apply:
        return apply_family(report, args.ts, confirm)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print_report(report)
    return 0


if __name__ == '__main__':
    sys.exit(main())
