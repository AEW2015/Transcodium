"""Differential verification against the independently built, frozen filter.so.

Run from a single CPU with the project benchmark clips. No media is retained.
"""
import ctypes as ct
import collections
import hashlib
import json
import os
from pathlib import Path
import random
import resource
import statistics
import subprocess
import time

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
REF=ROOT/'again/bench/filter.so'
VEC=HERE/'filter-avx2.so'
DETAIL=ROOT/'duel/sol/detail.so'
FF=Path.home()/'amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/ffmpeg'
W,H=854,480
Y=W*H
B=Y*3//2
S=107*60
rng=random.Random(821697641)
def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def load(path):
    fn=ct.CDLL(str(path)).adjust
    fn.argtypes=[ct.c_void_p,ct.c_void_p,ct.c_int,ct.c_int,ct.c_void_p,ct.c_int]
    fn.restype=None
    return fn
assert sha(REF)=='449edf9588957913889455e2e6412e6c23ef981450dc63ed03c4b07ec0e6072d'
assert sha(DETAIL)=='6398bc984f94716612e6a09d887f8e7e3a00e4b9d889b8afa60e2a792f344088'
assert os.sched_getaffinity(0)=={2},'use taskset -c 2 python3 -B verify.py'
assert 'avx2' in Path('/proc/cpuinfo').read_text()
lib=[load(REF),load(VEC)]
strength=ct.CDLL(str(DETAIL)).strength
strength.argtypes=[ct.c_void_p]
strength.restype=ct.c_int
class Buffer:
    def __init__(self,n,offset,fill):
        self.n=n
        self.buf=ct.create_string_buffer(n+256)
        self.addr=ct.addressof(self.buf)
        self.guard=b'\xd3'*64
        self.p=((self.addr+127)&~63)+offset
        self.view=memoryview((ct.c_uint8*n).from_address(self.p)).cast('B')
        ct.memset(self.addr,0xd3,n+256)
        ct.memset(self.p,fill,n)
    def check(self):
        assert ct.string_at(self.p-64,64)==ct.string_at(self.p+self.n,64)==self.guard

def patterns():
    def bits(x):
        return bytes([x])*Y
    def edge(p,q):
        return bytes([p,q])*(W//2)
    yield bits(0)
    yield bits(255)
    yield bits(0)
    yield bits(235)
    yield bits(16)
    yield bits(128)
    yield edge(255,0)*H
    yield (edge(255,0)+edge(0,255))*(H//2)
    yield (bytes(W)+bytes([255])*W)*(H//2)
    yield (bytes(range(256))*4)[:W]*H
    for a in (0,255):
        y=bytearray(bits(a))
        for py in (0,1,4,8,31,473,475,478,479):
            for px in (0,1,4,8,15,16,31,32,822,831,832,847,848,852,853):
                y[py*W+px]=255-a
        yield bytes(y)
    for t in range(4):
        yield b''.join(bytes([((x+t*13)//8+y//8)%2*255 for x in range(W)]) for y in range(H))
    for t in range(8):
        yield rng.randbytes(Y)

def inputs():
    for scene in ('01','02'):
        control=ROOT/f'next/sol/results/a15g1c5-90/{scene}/encode.json'
        rec=json.loads(control.read_text())
        digest=hashlib.sha256()
        cmd=[FF,'-hide_banner','-nostdin','-xerror','-v','error','-threads','1','-filter_threads','1',
             '-f','rawvideo','-pix_fmt','yuv420p','-video_size','1920x1080','-framerate','30',
             '-i',rec['source'],'-vf','scale=854:480:flags=lanczos,setsar=1',
             '-frames:v','90','-threads','1','-f','rawvideo','-']
        with subprocess.Popen(cmd,stdout=subprocess.PIPE) as p:
            for i in range(90):
                raw=p.stdout.read(B)
                assert len(raw)==B
                digest.update(raw)
                yield scene,i,raw
            assert not p.stdout.read(1) and p.wait()==0
        assert digest.hexdigest()==rec['native_sha256']
        report['native'][scene]=digest.hexdigest()

def profile(ns):
    quantiles=statistics.quantiles(ns,n=100,method='inclusive')
    return dict(n=len(ns),p50=statistics.median(ns)*1e-6,p95=quantiles[94]*1e-6,
                p99=quantiles[98]*1e-6,mean=statistics.mean(ns)*1e-6,max=max(ns)*1e-6)

report=dict(abi='adjust(in,out,code,base,prev,start)',size=[W,H],native={},
            hashes={str(p.relative_to(ROOT)):sha(p) for p in (REF,VEC,DETAIL,HERE/'filter.cpp',HERE/'verify.py')},
            cpu=2,cases={},milliseconds={})
timings={k:[[],[]] for k in 'mew'}
end_to_end={k:[] for k in 'mew'}
outputs=collections.defaultdict(hashlib.sha256)
counts=collections.Counter()
src=Buffer(B,3,0)
dst=[Buffer(B,13,0x3a),Buffer(B,31,0xc5)]
state={k:[Buffer(S,5,0x43),Buffer(S,17,0xf2)] for k in 'mew'}
stored=[]
def compare(raw,i,label,start,base=None):
    src.view[:]=raw
    if base is None:base=strength(src.p)
    assert 12<=base<=16
    for k in 'mew':
        st=state[k]
        # A new sequence must ignore stale previous samples. Use different
        # bytes on each side to make the reset observation independent.
        if start:
            for a in st:a.view[:]=rng.randbytes(S)
        for j in (i&1,1-(i&1)):
            lib[j](src.p,dst[j].p,ord(k),base,st[j].p,start)
            dst[j].check()
            st[j].check()
        assert src.view==raw
        assert dst[0].view==dst[1].view,(label,i,k,base,'output mismatch')
        assert st[0].view==st[1].view,(label,i,k,base,'history mismatch')
        assert dst[1].view[Y:]==raw[Y:]
        h=outputs[label+'_'+k]
        h.update(dst[1].view)
        h.update(st[1].view)
        counts[label+'_'+k]+=1
    src.check()
for scene,i,raw in inputs():
    compare(raw,i,scene,int(i==0))
    if i%6==0:stored.append(raw)
for i,y in enumerate(patterns()):
    raw=y+rng.randbytes(Y//2)
    for b in range(12,17):
        compare(raw,5*i+b-12,'limits',int(b==12 and i in (0,7,13)),b)
report['cases']={k:dict(pairs=n,output_state_sha256=outputs[k].hexdigest()) for k,n in counts.items()}
report['pairs']=sum(counts.values())
print('PASS all pixels, state and guards',report['pairs'],'pairs',flush=True)
# Warm caches, alternate library order, rotate actual flight frames. Exclude
# source preparation and independent validation from timing measurements.
for i in range(330):
    raw=stored[i%len(stored)]
    src.view[:]=raw
    b=strength(src.p)
    for k in 'mew':
        for j in (i&1,1-(i&1)):
            params=(src.p,dst[j].p,ord(k),b,state[k][j].p,int(i==0))
            t=time.perf_counter_ns()
            lib[j](*params)
            dt=time.perf_counter_ns()-t
            if i>=30:timings[k][j].append(dt)
        if i%30==0:assert dst[0].view==dst[1].view and state[k][0].view==state[k][1].view
for i in range(330):
    src.view[:]=stored[i%len(stored)]
    for k in 'mew':
        t=time.perf_counter_ns()
        lib[1](src.p,dst[1].p,ord(k),strength(src.p),state[k][1].p,int(i==0))
        dt=time.perf_counter_ns()-t
        if i>=30:end_to_end[k].append(dt)
for k in 'mew':
    old,new=map(profile,timings[k])
    full=profile(end_to_end[k])
    report['milliseconds'][k]=dict(original=old,avx2=new,with_strength=full,speedup=old['p50']/new['p50'])
    print(k,'p50 %.4f -> %.4f ms, new p95 %.4f, +strength p95 %.4f, speedup %.2fx'%(old['p50'],new['p50'],new['p95'],full['p95'],old['p50']/new['p50']))
report['rss_kib']={str(k):resource.getrusage(k).ru_maxrss for k in (resource.RUSAGE_SELF,resource.RUSAGE_CHILDREN)}
(HERE/'equivalence.json').write_text(json.dumps(report,indent=2)+'\n')
