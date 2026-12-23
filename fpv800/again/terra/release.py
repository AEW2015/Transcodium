"""Replay unrounded service traces through the exact host PayloadCap.
Clock times are synthetic ns for this CPU study. The payload sink counts all
actual AV1 bytes without modeling packet loss, propagation or decoding."""
from pathlib import Path
import os,sys,importlib.util,json,csv,math,bisect,hashlib
HERE=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('terra_limit',HERE.parents[1]/'next/link/limit.py')
limit=importlib.util.module_from_spec(spec);spec.loader.exec_module(limit)

class Clock:
    ns=0
    def read(self):return self.ns
    def advance(self,secs):self.ns+=math.ceil(secs*10**9)

def peak(sizes,stamps):
    assert stamps==sorted(stamps)
    return max(sum(sizes[bisect.bisect_right(stamps,t-10**9):j+1])for j,t in enumerate(stamps))
def write(path,rows):
    with path.open('w')as file:
        w=csv.DictWriter(file,fieldnames=rows[0]);w.writeheader();w.writerows(rows)

def replay(rows,raw=None):
    clock=Clock();gate=limit.PayloadCap(clock.read,clock.advance)
    offset=0;link=0;events=[];fragments=[];frames=[]
    def sink(segment):
        events.append(clock.read());fragments.append(len(segment))
    for j,r in enumerate(rows):
        size=int(r['bytes']);data=bytes(size) if raw is None else raw[offset:offset+size]
        assert len(data)==size
        offset+=size
        start=j*10**9//30
        produced=max(clock.ns,start)+12*int(r['codec_cycles'])+2400000
        clock.ns=produced
        first,head,done=gate.emit(data,sink)
        if head:link=max(link,first)+head*10000
        link=max(link,done)+(size-head)*10000
        frames.append(dict(frame=j,bytes=size,scheduled_ns=start,produced_ns=produced,first_ns=first,head_bytes=head,done_ns=done,
                           arrival_ms=link/1e6,delay_ms=link/1e6-j*1000/30))
    if raw is not None:assert len(raw)==offset
    sizes=[r['bytes']for r in frames]
    summary=dict(pictures=len(frames),av1_bytes=offset,max_30_bytes=max(sum(sizes[j-29:j+1])for j in range(29,len(rows))),
                 produced_peak=peak(sizes,[r['produced_ns']for r in frames]),done_peak=peak(sizes,[r['done_ns']for r in frames]),
                 payload_peak=peak(fragments,events),splits=sum(r['head_bytes']>0 for r in frames),
                 wait_max_ns=max(r['done_ns']-r['produced_ns']for r in frames),late=sum(r['delay_ms']>50 for r in frames),
                 late_plus5=sum(r['delay_ms']>45 for r in frames))
    assert max(summary[k]for k in ('max_30_bytes','done_peak','payload_peak'))<=100000
    assert summary['late']==0
    return frames,summary
if __name__=='__main__':
    records=[]
    for folder in sorted((HERE/'results').glob('mixcdef-*')):
        with (folder/'stream.csv').open() as f:rows=list(csv.DictReader(f))
        meta=json.loads((folder/'results.json').read_text())
        stream=HERE/'build/streams'/(folder.name+'.obu')
        if stream.exists():assert hashlib.sha256(stream.read_bytes()).hexdigest()==meta['obu_sha256']
        trace,summary=replay(rows,stream.read_bytes()if stream.exists()else None)
        write(folder/'admitted.csv',trace)
        record=dict(scene=meta['scene'],preset=meta['cdef_preset'],**summary,
             gate_sha256=hashlib.sha256(Path(spec.origin).read_bytes()).hexdigest(),
             trace_sha256=hashlib.sha256((folder/'admitted.csv').read_bytes()).hexdigest())
        print(record)
        records.append(record)
    write(HERE/'results/release.csv',records)
