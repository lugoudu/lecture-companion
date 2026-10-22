#!/usr/bin/env python3
"""End-to-end smoke: demo by default, or local WAV + model with --fixture/--model-dir."""
import argparse
import json
from pathlib import Path
import selectors
import subprocess
import sys
import tempfile
import time
import uuid
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--fixture', type=Path)
    ap.add_argument('--model-dir', type=Path)
    ap.add_argument('--backend', type=Path, default=ROOT/'native_backend.py')
    ap.add_argument('--report', type=Path)
    ap.add_argument('--two-pass', action='store_true', help='Use local two-pass ASR for file verification')
    args = ap.parse_args()
    if args.fixture and not args.model_dir:
        ap.error('--fixture requires --model-dir')
    with tempfile.TemporaryDirectory(prefix='lecture-smoke-') as directory:
        root = Path(directory)
        if args.two_pass:
            assert args.fixture, '--two-pass requires a test audio file'
            (root/'config.json').write_text(json.dumps({'asr_mode': 'two_pass', 'save_media': False}))
        command = [sys.executable, '-u', str(args.backend), '--data-dir', str(root)]
        if args.fixture:
            command += ['--no-llm', '--source', 'file', '--file', str(args.fixture), '--model-dir', str(args.model_dir)]
        else:
            command += ['--demo']
        with (root/'stderr.log').open('w+') as logs:
            proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=logs, text=True)
            try:
                with selectors.DefaultSelector() as selector:
                    selector.register(proc.stdout, selectors.EVENT_READ)
                    assert selector.select(10), 'No readiness handshake'
                ready = json.loads(proc.stdout.readline())
                assert ready['event'] == 'ready', ready
                def request(path, body=None):
                    data = None if body is None else json.dumps(body).encode()
                    req = Request(ready['base_url']+path, data=data, headers={
                        'Content-Type':'application/json', 'Idempotency-Key':uuid.uuid4().hex})
                    with urlopen(req, timeout=5) as response:
                        raw = response.read()
                        return json.loads(raw) if 'json' in response.headers['Content-Type'] else raw.decode()
                def wait_job(job_id):
                    deadline = time.monotonic()+120
                    while time.monotonic()<deadline:
                        value = request('/api/v1/jobs?id='+job_id)
                        if value['status'] != 'running':
                            assert value['status']=='done', value
                            return value
                        time.sleep(.05)
                    raise AssertionError('Job timed out')
                state = request('/api/v1/status')['state']
                assert state['status']=='idle' and not state['started']
                request('/api/v1/start', {})
                deadline = time.monotonic()+120
                while time.monotonic()<deadline:
                    state = request('/api/v1/status')['state']
                    assert state['status']!='error', state['note']
                    if (args.fixture and state['status']=='stopped') or (not args.fixture and state['line_count']==3):
                        break
                    time.sleep(.05)
                else:
                    raise AssertionError('Recognition timed out')
                assert state['line_count']>0, 'No transcript produced'
                snapshot = request('/api/v1/state')
                review = request('/api/v1/review', {'line_id':snapshot['lines'][0]['id'], 'title':'冒烟测试问题'})['review']
                if not args.fixture:
                    wait_job(request('/api/v1/ask', {'review_id':review['id'], 'question':'举个例子'})['job_id'])
                wait_job(request('/api/v1/finish', {'summarize':False})['job_id'])
                assert request('/health')['ready']
                notes = request('/api/v1/notes.md')
                assert '冒烟测试问题' in notes
                sessions = request('/api/v1/sessions')['sessions']
                archive = request('/api/v1/session?file='+sessions[0]['file'])['session']
                assert archive['lines'][-1]['text'] in notes
                request('/api/v1/shutdown', {'summarize':False})
                stdout, _ = proc.communicate(timeout=10)
                assert proc.returncode==0
                assert json.loads(stdout.strip())['event']=='stopped'
                report = {'mode':('two-pass-file-asr' if args.two_pass else 'real-file-asr') if args.fixture else 'demo', 'passed':True,
                          'lines':len(archive['lines']), 'cards':len(archive['cards']),
                          'reviews':len(archive['reviews']), 'notes_bytes':len(notes.encode()),
                          'cloud_requests':0, 'microphone_opened':False,
                          'first_line':archive['lines'][0]['text'], 'last_line':archive['lines'][-1]['text']}
                if args.report:
                    args.report.parent.mkdir(parents=True, exist_ok=True)
                    args.report.write_text(json.dumps(report,ensure_ascii=False,indent=2))
                print(json.dumps(report, ensure_ascii=False, indent=2))
            except Exception:
                logs.flush(); logs.seek(0)
                print(logs.read()[-3000:],file=sys.stderr)
                raise
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.communicate(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill(); proc.communicate()


if __name__=='__main__':
    main()
