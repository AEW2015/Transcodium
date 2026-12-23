"""Offline ioctl fixture. No device file may be opened by this test."""
from pathlib import Path
import ctypes as ct
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from time import perf_counter
from statistics import median
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'linux'))
import lpc7,fast_submit

p=Path(__file__).resolve().parent/'build/dma2'
vectors=[((p/f'test480-{j}-0.in').read_bytes(),(p/f'test480-{j}-0.out').read_bytes()) for j in range(3)]
assert all(len(x)==lpc7.FRAME_BYTES and len(y)==lpc7.ENVELOPE_BYTES for x,y in vectors)
assert all(b'\0' in x for x,_ in vectors)
fp=lpc7.FRAME
ids=[]
def fake(fd,cmd,request,mutate):
    assert fd==-1 and mutate and cmd in (lpc7.LPC7_FRAME,lpc7.LPC7_SPLIT)
    a,b,i,*zero=fp.unpack(request)
    assert zero==[0]*5 and a!=b and 0<=i<3
    x,y=vectors[i]
    assert ct.string_at(a,len(x))==x
    assert ct.string_at(b,len(y))==bytes(len(y))
    ids.append((b,id(request)))
    ct.memmove(b,y,len(y))
    fp.pack_into(request,0,a,b,i,8910000+i,2,0,lpc7.FRAME_BYTES//4,lpc7.ENVELOPE_BYTES//4)
    return 0
def compare(result,i):
    assert isinstance(result,lpc7.Upper)
    assert result.frame_id==i and result.dma_ns==8910000+i
    assert result.envelope==vectors[i][1] and result.c2h_words==lpc7.ENVELOPE_BYTES//4
    assert 0<result.ioctl_start_ns<=result.ioctl_return_ns
def reject(x):
    try:fast_submit.submit(-1,x,0,split=False)
    except ValueError:return
    raise AssertionError('accepted invalid completion or buffer')
with patch.object(fast_submit.fcntl,'ioctl',fake):
    for fn in [lpc7.submit,fast_submit.submit]:
        ids.clear()
        retained=[fn(-1,vectors[i][0],i,split=False) for i in range(3)]
        for i,r in enumerate(retained):compare(r,i)
        if fn is fast_submit.submit:assert len(set(ids))==1
    compare(fast_submit.submit(-1,vectors[1][0],1),1)
    reject(b'')
    reject(vectors[0][0][:-1])
    reject(vectors[0][0]+b'\0')
    barrier=Barrier(2)
    def worker(i):
        barrier.wait()
        result=fast_submit.submit(-1,vectors[i][0],i,split=False)
        compare(result,i)
        return ct.addressof(fast_submit._scratch.output)
    with ThreadPoolExecutor(2) as pool:
        assert len(set(pool.map(worker,[0,1])))==2
for field in [0,1,2,4,6,7]:
    def corrupt(fd,cmd,request,mutate):
        fake(fd,cmd,request,mutate)
        fields=list(fp.unpack(request))
        fields[field]^=1
        fp.pack_into(request,0,*fields)
        return 0
    with patch.object(fast_submit.fcntl,'ioctl',corrupt):reject(vectors[0][0])
with patch.object(fast_submit.fcntl,'ioctl',side_effect=OSError('simulated ioctl error')):
    try:fast_submit.submit(-1,vectors[0][0],0,split=False)
    except OSError:pass
    else:raise AssertionError('exception swallowed')
assert not fast_submit._scratch.active
print('PASS input bytes, zeroed storage, immutable returned results, reuse and per-thread isolation, split fallback, malformed buffer/completion and exception tests')

def benchmark(fd,cmd,request,mutate):
    assert fd==-1 and cmd==lpc7.LPC7_FRAME
    a,b,i,*_=fp.unpack(request)
    ct.memmove(b,vectors[i][1],lpc7.ENVELOPE_BYTES)
    fp.pack_into(request,0,a,b,i,8910000+i,2,0,lpc7.FRAME_BYTES//4,lpc7.ENVELOPE_BYTES//4)
    return 0
with patch.object(fast_submit.fcntl,'ioctl',benchmark):
    for fn in [lpc7.submit,fast_submit.submit]:
        costs=[]
        for t in range(50):
            i=t%3
            start=perf_counter()
            r=fn(-1,vectors[i][0],i,split=False)
            costs.append((perf_counter()-start)*1e3)
            compare(r,i)
        print(f'{fn.__module__} median {median(costs):.4f} ms, Python overhead and simulated output copy only, no kernel or hardware')
