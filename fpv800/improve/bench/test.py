from shared import *
from policy import Gain,adjust,_strength
import numpy as np
rng=np.random.default_rng(20261222)
r=Gain('g001c5q15r')
for j in range(16):
    assert r.select(j==0)==95
    r.accept(1700)
assert r.select(False)==89
for j in range(8):r.accept(2800)
assert r.select(False)==95
assert r.select(True)==95 and not r.recent
for i in range(12):
    data=rng.integers(0,256,BYTES,dtype='uint8')
    if i==0:data[:]=128
    ctrl=Gain('g001c5q15')
    ref,_=run_frame(ctrl,data)
    out=np.empty_like(data)
    adjust(data.ctypes.data,out.ctypes.data,0,_strength(data.ctypes.data),ctrl.samples.ctypes.data,1)
    assert out.tobytes()==ref.tobytes()
    for flag in 'mewr':
        p=Gain('g001c5q15'+flag)
        for n in range(2):
            y,_=run_frame(p,data)
            assert y[W*H:]==memoryview(data)[W*H:]
            assert np.min(np.frombuffer(y[:W*H],np.uint8))>=16 and np.max(np.frombuffer(y[:W*H],np.uint8))<=235
print('PASS native filter equivalence, bounds, chroma, key reset and undershoot controls')
import flight
def paired():
    a,b=Gain('g001c5q15a'),Gain('g001c5q15e')
    for j in range(27):
        row=rng.integers(0,256,BYTES,dtype='uint8')
        assert bytes(a.apply(row)[0])==bytes(b.apply(row)[0])
        key=j in (0,26)
        assert a.select(key)==(89 if 16<=j<21 else 95),j
        a.accept(1700 if j<16 else 3100)
paired()
flight.activate()
paired()
print('PASS adaptive AQ with edge filter, exact scalar and AVX2')
