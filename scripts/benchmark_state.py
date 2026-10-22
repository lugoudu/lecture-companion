#!/usr/bin/env python3
"""Synthetic serialization microbenchmark, not a UI/ASR/energy measurement."""
import argparse
import json
from pathlib import Path
import statistics
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import companion


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--report', type=Path)
    args = ap.parse_args()
    store = companion.Store()
    store.d['lines'] = [{'id':i+1,'t':'90:00','text':'这是课堂转写内容，用于测试长课堂增量同步。'*5} for i in range(10000)]
    def full():
        return json.dumps(store.snapshot(),ensure_ascii=False).encode()
    def incremental():
        return json.dumps(store.delta(companion.SESSION_ID,10000,0),ensure_ascii=False).encode()
    def measure(fn):
        values=[]
        for _ in range(30):
            start=time.perf_counter(); payload=fn(); values.append((time.perf_counter()-start)*1000)
        return {'median_ms':round(statistics.median(values),3),'bytes':len(payload)}
    report={'scope':'in-process snapshot + JSON serialization, 10000 synthetic lines, no new content',
            'full':measure(full),'delta':measure(incremental),'iterations':30}
    if args.report:
        args.report.parent.mkdir(parents=True,exist_ok=True)
        args.report.write_text(json.dumps(report,indent=2))
    print(json.dumps(report,indent=2))


if __name__=='__main__':
    main()
