"""Bit-exact SIMD checks on randomized and calibrated frames, timed in rotation."""
from pathlib import Path
import argparse,hashlib,json,sys,time
import numpy as np
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
sys.path.insert(0,str(ROOT))
from pilot.astra.optimized import Filter,Generic,FAST
from pilot.astra.receiver import GROUPS,CURRENT,PARAMS,LIB,OLD_LIB
from pilot.astra.tune import check,HASH,decoder,SIZE
assert PARAMS==CURRENT+(2,14)

def compare(sequence):
    f={'steep12':Generic(params=CURRENT),'scalar':Generic(params=PARAMS),'vector':Filter(params=PARAMS)}
    for q in f.values():q.apply(bytes(SIZE))
    hashes=hashlib.sha256()
    elapsed={key:[]for key in f}
    contacts=[]
    keys=list(f)
    for i,image in enumerate(sequence):
        pos=i%3
        for key in keys[pos:]+keys[:pos]:
            branch=f[key]
            t=time.perf_counter_ns()
            branch.apply(image)
            elapsed[key].append(time.perf_counter_ns()-t)
        a=f['scalar'];b=f['vector']
        if not np.array_equal(a.tmp,b.tmp):
            k=np.where(a.tmp!=b.tmp)[0]
            raise AssertionError((i,len(k),k[:10],a.tmp[k[:10]],b.tmp[k[:10]],a.mild_count,b.mild_count))
        assert np.array_equal(a.out,b.out) and a.mild_count==b.mild_count
        contacts.append(a.mild_count)
        hashes.update(a.view)
    return dict(pictures=len(contacts),bytes=len(contacts)*SIZE,fraction=np.mean(contacts)/GROUPS,
        digest=hashes.hexdigest(),timings={k:dict(p50_ms=np.median(dt)*1e-6,p95_ms=np.percentile(dt,95)*1e-6)
            for k,dt in elapsed.items()})

def patterns():
    rng=np.random.default_rng(784)
    for x in [0,16,128,235,255]:yield bytes([x])*SIZE
    for i in range(32):
        frame=rng.integers(0,256,SIZE,dtype=np.uint8)
        if i<8:frame[:854*480]=rng.integers(104,104+(i+1)*5,854*480,dtype=np.uint8)
        elif i<16:
            frame[:854*480]=rng.integers(5,250,(30,54),dtype=np.uint8).repeat(16,0).repeat(16,1)[:,:854].ravel()
        elif i<24:frame[:854*480]=rng.choice(np.uint8([0,16,28,30,223,253,255]),854*480)
        yield frame

def sequence(d):
    with decoder(d/'stream.obu')as dec:
        for j in range(270):
            raw=dec.stdout.read(SIZE)
            assert len(raw)==SIZE
            yield raw
        assert not dec.stdout.read(1) and dec.wait()==0

if __name__=='__main__':
    if not __debug__:raise RuntimeError('assertions required')
    ap=argparse.ArgumentParser()
    ap.add_argument('dirs',type=Path,nargs='*')
    ap.add_argument('--out',type=Path)
    x=ap.parse_args()
    data={'random':compare(patterns())}
    print('patterns',data['random'],flush=True)
    for d in x.dirs:
        m,ids=check(d)
        result=compare(sequence(d))
        print(m['arch'],m['scene'],result,flush=True)
        data[m['arch']+m['scene']]=dict(ids=ids,**result)
    data['params']=PARAMS
    data['files']={str(p.relative_to(ROOT)):HASH(p)for p in [HERE/'fast.cpp',HERE/'optimized.py',HERE/'check_fast.py',FAST,LIB,OLD_LIB]}
    if x.out is not None:
        assert HERE in x.out.resolve().parents
        with x.out.open('x')as f:json.dump(data,f,indent=1)
