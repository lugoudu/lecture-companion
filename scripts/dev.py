#!/usr/bin/env python3
"""Project commands: check, native-check, build, status, worktree TASK ROLE."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def run(args, *, capture=False, cwd=ROOT):
    env = dict(os.environ)
    env.pop('LC_TEST_REAL_ASR', None)
    return subprocess.run(args, cwd=cwd, env=env, check=True, text=True,
                          stdout=subprocess.PIPE if capture else None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for command in ('check', 'native-check', 'build', 'status'):
        commands.add_parser(command)
    wt = commands.add_parser('worktree')
    wt.add_argument('task', help='e.g. LC-002')
    wt.add_argument('role', choices=['backend', 'native', 'reading', 'review'])
    args = parser.parse_args()
    python = str(ROOT / '.venv/bin/python')
    if args.command == 'check':
        if not Path(python).exists():
            parser.error('Missing .venv; configure the local Python environment first.')
        if not shutil.which('node'):
            parser.error('Node.js is required for reading bridge checks.')
        run([python, '-m', 'unittest', 'discover', '-s', 'tests', '-v'])
        for source in ('static/app.js', 'static/reading/bridge.js', 'static/reading/report.js'):
            run(['node', '--check', source])
        run(['node', 'tests/test_reading_bridge.cjs'])
        run(['node', 'tests/test_report_render.cjs'])
        run([python, 'scripts/smoke_native_backend.py'])
    elif args.command == 'native-check':
        run(['bash', 'scripts/check_native.sh'])
    elif args.command == 'build':
        run(['bash', 'scripts/build_native.sh'])
    elif args.command == 'status':
        run(['git', 'status', '--short', '--branch'])
        run(['git', 'worktree', 'list'])
        for task in json.loads((ROOT / 'docs/tasks.json').read_text())['tasks']:
            print(f"{task['id']:8} {task['status']:12} {task['title']}")
    else:
        if not re.fullmatch(r'LC-[0-9]+', args.task):
            parser.error('Task ID must match LC-<number>.')
        common = Path(run(['git', 'rev-parse', '--path-format=absolute', '--git-common-dir'], capture=True).stdout.strip()).parent
        if common != ROOT:
            parser.error('Create worktrees from the main project checkout.')
        if run(['git', 'status', '--porcelain', '--untracked-files=no'], capture=True).stdout.strip():
            parser.error('Commit or resolve tracked changes before creating a worktree; nothing was stashed.')
        tasks = json.loads((ROOT / 'docs/tasks.json').read_text())['tasks']
        if args.task not in {t['id'] for t in tasks}:
            parser.error('Register the task in docs/tasks.json first.')
        branch = f'task/{args.task.lower()}-{args.role}'
        target = ROOT.parent / (ROOT.name + '-worktrees') / f'{args.task.lower()}-{args.role}'
        if target.exists():
            parser.error(f'Existing directory: {target}; inspect it rather than overwrite it.')
        target.parent.mkdir(exist_ok=True)
        run(['git', 'worktree', 'add', '-b', branch, str(target), 'main'])
        if (ROOT / '.venv').is_dir():
            (target / '.venv').symlink_to(ROOT / '.venv', target_is_directory=True)
        shutil.copy2(target / 'config.example.json', target / 'config.json')
        (target / '.worktree.json').write_text(json.dumps({
            'project_key': str(ROOT), 'task': args.task, 'role': args.role,
            'branch': branch, 'runtime_mode': 'demo',
        }, indent=2) + '\n')
        print(f'Worktree ready: {target}\nUse LC_MODE=demo. No keys, models, or classroom data were copied.')
        print('The shared .venv is for execution only; use a separate environment for dependency changes.')


if __name__ == '__main__':
    try:
        main()
    except subprocess.CalledProcessError as exc:
        sys.exit(exc.returncode)
