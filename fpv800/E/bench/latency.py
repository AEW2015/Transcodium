"""Measure per-thread submission CPU time apart from the blocking ioctl."""
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
for arch in 'EFGHJK':
    p=ROOT/arch/'build/paired_capture.py'
    s=p.read_text()
    if 'thread_time_ns' in s:continue
    s=s.replace('        j=len(frames)','        cpu_start=time.thread_time_ns()\n        j=len(frames)').replace('        done=time.monotonic_ns()','        done=time.monotonic_ns()\n        cpu_ns=time.thread_time_ns()-cpu_start').replace('pack_start_ns=packed_start,requests=1','pack_start_ns=packed_start,cpu_ns=cpu_ns,requests=1')
    assert 'cpu_ns=cpu_ns' in s
    p.write_text(s)
