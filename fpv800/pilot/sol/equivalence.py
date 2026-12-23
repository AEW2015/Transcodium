"""Scalar vs AVX2 conditioner at every input strength including the proposed extra +4."""
import ctypes as ct,json,hashlib
from pathlib import Path
import numpy as np
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
def verify():
    files=[ROOT/'pilot/bench/filter.so',ROOT/'again/sol/vector/filter-avx2.so']
    adjust=[ct.CDLL(str(lib)).adjust for lib in files]
    for f in adjust:
        f.argtypes=[ct.c_void_p,ct.c_void_p,ct.c_int,ct.c_int,ct.c_void_p,ct.c_int]
        f.restype=None
    n=854*480
    rng=np.random.default_rng(20261223)
    x=np.empty(n*3//2,np.uint8)
    y=[np.empty_like(x)for _ in adjust]
    prev=[np.zeros((60,107),np.uint8) for _ in adjust]
    count=0
    for z in (0,1,2,4):
        for base in range(12,17):
            for i in range(6):
                x[:]=rng.integers(0,256,len(x),dtype=np.uint8)
                if i==1:x[:n]=(x[:n]>127).astype(np.uint8)*255
                if i==2:x[:n]=0;x[::101]=255
                if i==3:x[:n]=255;x[::101]=0
                if i==4:x[:n]=17
                for j,f in enumerate(adjust):
                    f(x.ctypes.data,y[j].ctypes.data,ord('e'),base+z,prev[j].ctypes.data,i==0)
                assert np.array_equal(y[0],y[1]) and np.array_equal(prev[0],prev[1])
                assert np.array_equal(x[n:],y[0][n:])
                assert np.all((16<=y[0][:n])&(y[0][:n]<=235))
                count+=1
    return dict(cases=count,seed=20261223,base=[12,16],extra=[0,1,2,4],files={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in files})
if __name__=='__main__':
    result=verify();print(result)
    (HERE/'results/equivalence.json').write_text(json.dumps(result,indent=2)+'\n')
