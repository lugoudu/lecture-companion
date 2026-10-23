#!/usr/bin/env python
"""给已保存的课堂补生成课后报告。

用法：
    .venv/bin/python scripts/report_archive.py sessions/20261021-195755-416285.json
    .venv/bin/python scripts/report_archive.py 20261021-195755-416285          # 可省扩展名
    .venv/bin/python scripts/report_archive.py --latest                        # 最近一节

生成结果写回该课堂 JSON 的 report 字段，应用再次打开即可看到。
不上传音频，只读转写/笔记/疑问，调用当前配置的模型。
"""
import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import learning  # noqa: E402
import reporting  # noqa: E402


def resolve(target: str) -> Path:
    path = Path(target)
    if path.is_absolute() and path.exists():
        return path
    candidate = ROOT / target
    if candidate.exists():
        return candidate
    candidate = ROOT / 'sessions' / target
    if candidate.exists():
        return candidate
    if not candidate.suffix:
        candidate = candidate.with_suffix('.json')
        if candidate.exists():
            return candidate
    raise SystemExit(f'找不到课堂文件：{target}')


def latest() -> Path:
    files = sorted((ROOT / 'sessions').glob('*.json'))
    if not files:
        raise SystemExit('sessions 目录里没有课堂记录')
    return files[-1]


def main() -> int:
    parser = argparse.ArgumentParser(description='为已保存的课堂生成课后报告')
    parser.add_argument('session', nargs='?', help='课堂 JSON 路径或文件名')
    parser.add_argument('--latest', action='store_true', help='使用最近一节课堂')
    parser.add_argument('--force', action='store_true', help='已有报告也重新生成')
    args = parser.parse_args()

    path = latest() if args.latest or not args.session else resolve(args.session)
    data = json.loads(path.read_text(encoding='utf-8'))
    lines = data.get('lines') or []
    if not lines:
        print(f'{path.name} 没有转写内容，无法生成报告')
        return 1

    if (data.get('report') or {}).get('markdown') and not args.force:
        print(f'{path.name} 已有报告（{len(data["report"]["markdown"])} 字），加 --force 可重新生成')
        return 0

    cfg = json.loads((ROOT / 'config.json').read_text(encoding='utf-8'))
    llm = learning.select_llm(cfg, False)
    if not llm:
        print('config.json 里没有可用的模型配置')
        return 1

    chars = sum(len(line.get('text', '')) for line in lines)
    print(f'{path.name}：{len(lines)} 行 / {chars} 字，使用 {llm.get("model")} 生成中…')

    started = datetime.now()
    markdown = reporting.generate(llm, data, call=learning.post)
    data['report'] = {
        'markdown': markdown,
        'status': 'done',
        'generated_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'model': llm.get('model', ''),
        'error': '',
    }
    tmp = path.with_suffix('.json.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding='utf-8')
    tmp.replace(path)

    seconds = (datetime.now() - started).total_seconds()
    print(f'完成：{len(markdown)} 字，用时 {seconds:.1f}s，已写回 {path.name}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
