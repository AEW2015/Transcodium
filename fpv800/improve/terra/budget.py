"""Sensitivity of a three-stripe LPDDR4 CDEF pass. Timing scenarios only.

Use real 270-tick H service and AXI counters. Add two bytes per packet,
the same syntax growth observed on both earlier g1c5aq15 CDEF prefixes.
Actual future coefficient bytes, stalls, routed clock and quality are unknown.
"""
import csv,sys,json,hashlib,statistics,math,collections
from pathlib import Path
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
sys.path.insert(0,str(HERE.parent/'bench'))
from limit import PayloadCap
PERIOD=1_000_000_000
def rows(p):
    with p.open()as f:return list(csv.DictReader(f))
def ns(cycles):return cycles*12
def p95(v):return statistics.quantiles(v,n=100,method='inclusive')[94]
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def kernel_proofs():
    data=[]
    for p in (ROOT/'next/terra/results').glob('*/kernel.json'):
        v=json.loads(p.read_text());assert v['nominal_cycles']==176
        data.append(digest(p))
    assert len(data)==2
    return data

def simulate(trace,stalls,position,extra):
    class Clock:
        now=0
        tx=0
        peak=0
        split=0
        total=0
        window=collections.deque()
        def sleep(self,t):self.now+=math.ceil(PERIOD*t)
        def send(self,piece):
            while self.window and self.window[0][0]<=self.now-PERIOD:self.total-=self.window.popleft()[1]
            self.total+=len(piece);self.peak=max(self.peak,self.total)
            self.window.append((self.now,len(piece)))
            assert self.total<=100000
            self.tx=max(self.now,self.tx)+10000*len(piece)
    t=Clock();lim=PayloadCap(lambda:t.now,t.sleep)
    timings=[];wait=[];slack=[];d=[];next_free=0
    nbytes=0
    for j,r in enumerate(trace):
        target=int(r['scheduled_ns'])
        observed=int(r['first_ns'])
        assert int(r['frame'])==j and observed>=target
        n=int(r['bytes'])+(0 if position=='baseline' else 2)
        assert 0<n<=3333
        nbytes+=n
        # Single kernel. All 7168 patches active. 12 extra memory service
        # clocks and 4 control bubbles per patch, plus one 17-word raw
        # load and a 17-word filtered pack per record.
        kernel=7168*(176+12+4)
        pack=1792*34
        # Read raw 15232 beats, write filtered, verify filtered in place.
        # 64-beat, 4KiB-aligned bursts plus 8 clocks per transaction.
        # Replay measured combined R and W no-progress cycles with a
        # multiplier, including the worst measured inter on raw keys.
        axibeats=15232*3
        assert axibeats%64==0
        axi=axibeats+(axibeats//64)*8+stalls
        runtime=ns(kernel+pack+axi)+extra*1_000_000 if position!='baseline' else 0
        timings.append(runtime/1e6)
        wait.append(max(0,next_free-target)/1e6)
        t.now=observed+max(0,next_free-target)+(runtime if position=='inline' else 0)
        begin,sent,end=lim.emit(bytes(n),t.send)
        t.split+=sent>0
        next_free=end+(runtime if position=='background' else 0)
        slack.append((target+PERIOD/30-next_free)/1e6)
        d.append((t.tx-target)/1e6)
    return dict(position=position,stall_ticks=stalls,extra_ms=extra,frames=len(trace),mean_kbps=nbytes*.24/len(trace),
           peak_admitted_bytes=t.peak,split_packets=t.split,filter_ms=max(timings),initial_stalls=sum(v>0 for v in wait),
           min_slack_ms=min(slack),d95_ms=p95(d),max_ms=max(d),late=sum(v>50 for v in d),late_plus5=sum(v>45 for v in d))
def run():
    proof=kernel_proofs()
    table=[];profiles=[]
    receipts=json.loads((HERE/'ring.json').read_text())
    for r in receipts:
        p=(Path(sys.argv[1])if len(sys.argv)>1 else ROOT/'improve/records/tuneH-g001c5q15e-full/H-480p30')/r['scene']/'stream.csv'
        assert digest(p)==r['source_trace']
        data=rows(p)
        assert len(data)==270 and all(int(t['write_beats'])==int(t['verify_beats'])==15232 for t in data)
        max_stall=max(int(t['write_wait'])+int(t['read_wait']) for t in data)
        profiles.append(dict(scene=r['scene'],digest=r['source_trace'],max_stall=max_stall,prior_bytes=sum(int(t['prior_beats'])*32 for t in data)))
        def trial(position,scale,extra):
            table.append(dict(scene=r['scene'],stall_scale=scale,**simulate(data,scale*max_stall,position,extra)))
        trial('baseline',0,0)
        trial('inline',1,0)
        for scale,extras in ((1,[0,2,4,6,8]),(4,[0,2,4]),(8,[0,2])):
            for extra in extras:trial('background',scale,extra)
    with (HERE/'budget.csv').open('w')as f:
        w=csv.DictWriter(f,fieldnames=table[0]);w.writeheader();w.writerows(table)
    (HERE/'budget.json').write_text(json.dumps(dict(inputs=profiles,kernel_proofs=proof,limiter=digest(HERE.parent/'bench/limit.py')),indent=1))
if __name__=='__main__':run()
