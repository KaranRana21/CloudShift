"""Repeatable synthetic local benchmark; no cloud or production performance claims."""
import argparse
import json
import tempfile
import time
from pathlib import Path
from cloudshift.engine import Engine


def benchmark(count, size):
    with tempfile.TemporaryDirectory() as tmp:
        db=Path(tmp)/'bench.db'
        e=Engine(db)
        started=time.perf_counter()
        e.seed(count,size=size)
        seeded=time.perf_counter()
        e.command('stage_batch','ops','batch1')
        e.command('stage_batch','ops','batch2')
        staged=time.perf_counter()
        jobs=e.snapshot()['jobs']
        assert all(j['status']=='VERIFIED' for j in jobs)
        for j in jobs:
            e.command('approve','approver',j['id']+'approve',j['id'])
            e.command('cutover','operator',j['id']+'cut',j['id'])
        cut=time.perf_counter()
        for j in reversed(jobs):
            e.command('rollback','operator',j['id']+'rollback',j['id'])
        rolled=time.perf_counter()
        s=e.snapshot()
        assert s['audit_verified'] and s['counts']['ROLLED_BACK']==count
        return dict(synthetic_jobs=count, artifact_bytes=size,
                   total_snapshot_bytes=count*size,
                   stage_attempts=sum(j['attempts'] for j in s['jobs']),
                   audit_events=s['audit_events'], audit_chain_valid=s['audit_verified'],
                   seed_seconds=round(seeded-started,4), stage_seconds=round(staged-seeded,4),
                   cutover_seconds=round(cut-staged,4), rollback_seconds=round(rolled-cut,4),
                   stage_jobs_per_second=round(count/(staged-seeded),2),
                   note='SQLite local process; includes one deterministic corruption and retry; not AWS or production throughput')


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--count',type=int,default=100);p.add_argument('--size',type=int,default=65536);args=p.parse_args()
    print(json.dumps(benchmark(args.count,args.size),indent=2))
