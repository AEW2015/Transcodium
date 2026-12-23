"""What-if replay only. No packet editing, frame filtering or new FPGA execution.

Run with python3 -B improve/diagnostics/budget.py from fpv800/.
The baseline uses both measured admission timestamps. Alternative budgets
assume an encoder can meet a per-picture ceiling on the entire AV1 packet.
Keep recorded first-ready times, charge prior sender blocking, replay split
admission with exact timer wakeups, and serialize at the net payload rate.
The model cannot establish quality, future coding cost or a real radio delay.
"""
from bisect import bisect_right
from collections import deque
from pathlib import Path
import csv,hashlib,json,math,statistics

OUT=Path(__file__).resolve().parent
ROOT=OUT.parent

def write(name,rows):
    with (OUT/name).open("w") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

def load(d):
    def read(k):return json.loads((d/k).read_text())
    hashes=read("verified.json")
    for k in ("stream.csv","scores.json","audit.json"):
        assert hashlib.sha256((d/k).read_bytes()).hexdigest()==hashes[k]
    with (d/"stream.csv").open() as f:
        rows=[{k:int(r[k]) for k in ("frame","scheduled_ns","start_ns","first_ns","head_bytes","done_ns","bytes","key")} for r in csv.DictReader(f)]
    t=read("scores.json")
    a=read("audit.json")
    assert [r["frame"] for r in rows]==t["selected"]==list(range(len(rows)))
    assert [r["bytes"] for r in rows]==t["bytes"]
    assert [r["frame"] for r in rows if r["key"]]==a["keys"]
    return rows,t,a

def p95(values):
    v=sorted(values)
    k=.95*(len(v)-1)
    low=math.floor(k)
    return v[low]+(k-low)*(v[math.ceil(k)]-v[low])

def peak(parts):
    ts=[];total=[0]
    best=0
    for t,n in parts:
        assert n>0 and (not ts or t>=ts[-1])
        ts.append(t)
        total.append(total[-1]+n)
        best=max(best,total[-1]-total[bisect_right(ts,t-10**9)])
    return best

def replay(rows,kbps,ceiling):
    # Timestamps in ns relative to the start of the recording.
    base=rows[0]["scheduled_ns"]
    limit=kbps*125
    due=deque()
    in_use=done=wire=0
    parts=[];packets=[];delays=[]
    for r in rows:
        n=r["bytes"]
        if not ceiling:
            first=r["first_ns"]-base
            head=r["head_bytes"]
            done=r["done_ns"]-base
        else:
            n=min(ceiling,n)
            first=r["first_ns"]-base+max(0,done-(r["start_ns"]-base))
            while due and due[0][0]<=first:
                in_use-=due.popleft()[1]
            head=min(n,limit-in_use)
            if head==n:head=0
            done=first
            while in_use+n>limit:
                done,returned=due.popleft()
                in_use-=returned
            in_use+=n
            due.append((done+10**9,n))
        if head:
            parts.append((first,head))
            wire=max(first,wire)+head*8e6/kbps
        parts.append((done,n-head))
        packets.append((done,n))
        wire=max(wire,done)+(n-head)*8e6/kbps
        delays.append((wire-(r["scheduled_ns"]-base))/1e6)
    admitted=peak(parts)
    if ceiling:
        assert admitted<=limit and peak(packets)<=limit
        assert 30*ceiling<=limit
    return delays,admitted

def main():
    assert __debug__
    budgets=[];refresh=[]
    for run in ("wideF","wideH"):
        paths=sorted((ROOT/"records").glob(run+"-*/*/*"))
        assert [d.name for d in paths]==[f"{i:02}" for i in range(1,17)]
        data=[load(d) for d in paths]
        for d,(rows,t,a) in zip(paths[:2],data[:2]):
            q=t["held_vmaf"]
            for prev,k in zip(a["keys"],a["keys"][1:]):
                if k-prev!=90 or any(abs(k-c)<10 for c in a["cuts"]):continue
                assert k+10<=len(q)
                refresh.append(dict(run=run,scene=d.name,frame=k,key_minus_previous=q[k]-q[k-1],
                                    next_10_including_key_minus_prior_10=statistics.mean(q[k:k+10])-statistics.mean(q[k-10:k])))
        for scope,clips in (("flight",data[:2]),("suite",data)):
            sizes=[r["bytes"] for rows,_,_ in clips for r in rows]
            for kbps,cap in [(800,None),(784,None),(784,3266),(784,3250),(784,3200)]:
                delay=[];peak_bytes=0
                for rows,t,_ in clips:
                    deltas,p=replay(rows,kbps,cap)
                    if kbps==800:
                        assert all(abs(x-y)<1e-6 for x,y in zip(deltas,t["delay_ms"],strict=True))
                    delay.extend(deltas)
                    peak_bytes=max(peak_bytes,p)
                excess=sum(max(0,n-cap) for n in sizes) if cap else 0
                budgets.append(dict(run=run,scope=scope,frames=len(delay),net_kbps=kbps,
                    admission="idealized retune" if cap else "recorded",target_packet_bytes=cap,
                    bytes_above_target=excess,pct_of_bytes_above=round(100*excess/sum(sizes),4),
                    frames_above=sum(n>cap for n in sizes) if cap else 0,peak_admitted_bytes_in_second=peak_bytes,
                    p95_ms=round(p95(delay),3),late_50=sum(x>50 for x in delay),late_with_extra_5_ms=sum(x>45 for x in delay)))
    write("budget.csv",budgets)
    write("refresh.csv",refresh)

if __name__=="__main__":main()
