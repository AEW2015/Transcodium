"""Compare every output byte against an independent scalar-equivalent NumPy filter."""
from pathlib import Path
import hashlib,json,time,ctypes as ct
import numpy as np
from policy import Policy,W,H,SIZE

def require(ok):
    if not ok:raise AssertionError()

def blur(y,k):
    radius=k//2
    # Independent summed-area oracle with 64-bit accumulation.
    im=np.pad(y,radius,mode='reflect')
    ii=np.pad(im,((1,0),(1,0))).cumsum(0).cumsum(1)
    return (ii[k:,k:]+ii[:-k,:-k]-ii[k:,:-k]-ii[:-k,k:]+k*k//2)//(k*k)

def main():
    src=Path(__file__).resolve().parent
    roots=src.parents[1]
    require(all(x*49637>>23==x//169 for x in range(256*169)))
    require(all(x*7282>>16==x//9 for x in range(256*9)))
    rng=np.random.default_rng(73)
    row=np.arange(W,dtype=np.uint8)
    native=roots/'work/01-480p30-30.i420'
    with native.open('rb') as f:
        fixtures=[f.read(SIZE) for j in range(3)]
    fixtures+=[bytes([v])*SIZE for v in (0,16,126,235,255)]
    fixtures+=[np.resize(row,SIZE),rng.integers(0,256,SIZE+1,dtype=np.uint8)[1:]]
    for wrong in (b'',bytes(3),bytes(SIZE-1),bytes(SIZE+1)):
        try:Policy(W,H).apply(wrong)
        except ValueError:pass
        else:raise AssertionError('accepted bad frame')
    test=Policy(W,H)
    digest=hashlib.sha256()
    ptr=None
    for i,raw in enumerate(fixtures):
        b=memoryview(raw).cast('B').toreadonly()
        ref=bytes(b)
        y=np.frombuffer(ref,dtype=np.uint8,count=W*H).reshape(H,W).astype(np.int32)
        res,gain=test.apply(b)
        require(res.readonly and res.c_contiguous and len(res)==SIZE and b==ref)
        require(res[W*H:]==b[W*H:])
        actual=np.frombuffer(res,np.uint8,count=W*H).reshape(H,W)
        if ptr is None:ptr=actual.ctypes.data
        require(ptr==actual.ctypes.data)
        # Re-evaluate activity and expected limits from untiled samples.
        c=y[4:476:8,4:850:8]
        a=(y[4:476:8,0:846:8]+y[4:476:8,8:854:8]+y[0:472:8,4:850:8]+y[8:480:8,4:850:8]+2)//4
        spatial=np.minimum(16,abs(c-a)).mean()
        signal=y[4::8,4::8]
        history=10 if i==0 else (history*5+3*abs(signal-prev).mean())/8
        prev=signal
        strength=max(2,min(10,int(2+.6*spatial+.24*history)))
        require(gain==(5 if history>11 else 9))
        correction=np.clip(((blur(y,3)-blur(y,13))*strength+8)//16,-2*strength,2*strength)
        expect=np.clip(y+correction,0,255)
        require(np.array_equal(actual,expect))
        digest.update(res)
    try:test.apply(res)
    except ValueError:pass
    else:raise AssertionError('accepted self alias')
    # Dedicated hot-path microbenchmark, no FPGA, camera, I/O or tiler.
    ticks=[]
    src_frame=memoryview(fixtures[0])
    for j in range(550):
        start=time.perf_counter_ns()
        test.apply(src_frame)
        ticks.append((time.perf_counter_ns()-start)/1e3)
    print(json.dumps(dict(status='PASS',fixtures=len(fixtures),sha256=digest.hexdigest(),sample_size=500,
        warm_us=dict(zip(['p50','p95','p99','max'],np.percentile(ticks[50:],[50,95,99,100]))),
        sources={p:hashlib.sha256((src/p).read_bytes()).hexdigest() for p in ['condition.cpp','condition.so','policy.py','check.py']}),indent=2))
if __name__=='__main__':main()
