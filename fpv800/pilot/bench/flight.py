"""Use the byte-exact vector conditioner on new 480p flights, replay scalar offline."""
from shared import *
import ctypes as ct
import policy,run
import numpy as np
def activate():
    p=ROOT/'again/sol/vector/filter-avx2.so'
    assert __debug__ and digest(p)=='d7c994ed95f177e7b75406fc1391e10031f4ce833dfec2f45f3c2bee39d22de4'
    assert 'avx2' in Path('/proc/cpuinfo').read_text().split()
    scalar=policy.adjust
    fast=ct.CDLL(str(p)).adjust
    fast.argtypes=scalar.argtypes
    fast.restype=None
    seed=np.random.default_rng(480)
    state=np.zeros((2,60,107),np.uint8)
    out=np.zeros((2,BYTES),np.uint8)
    for control in 'mew':
        for frame in range(5):
            src=seed.integers(0,256,size=BYTES,dtype=np.uint8)
            for j,func in enumerate([scalar,fast]):
                func(src.ctypes.data,out[j].ctypes.data,ord(control),12+2*frame,state[j].ctypes.data,int(frame==0))
            assert np.array_equal(out[0],out[1]) and np.array_equal(state[0],state[1])
    policy.adjust=fast
    data=BASE.parent/'terra'
    scalar=policy.load_detail(data/'oracle.so')
    fast=policy.load_detail(data/'filter.so')
    state.fill(0)
    for frame in range(6):
        src=seed.integers(0,256,size=BYTES,dtype=np.uint8)
        for j,func in enumerate([scalar,fast]):
            func(src.ctypes.data,out[j].ctypes.data,ord('j'),12+frame%5,state[j].ctypes.data,int(frame==0))
        assert np.array_equal(out[0],out[1]) and np.array_equal(state[0],state[1])
    policy.detail=fast
if __name__=='__main__':
    activate()
    run.main()
