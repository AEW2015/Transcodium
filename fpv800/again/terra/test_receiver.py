"""Independent integer oracle for the frozen filter. Uses no external media."""
import os
os.environ['OPENBLAS_NUM_THREADS']='1'
from receiver import Filter,DEFAULT
import numpy as np

def axis(plane,stride,radius,cut,amp,slope):
    for x in range(stride,plane.shape[1]-radius+1,stride):
        gap=plane[:,x]-plane[:,x-1]
        sign=np.where(gap<0,-1,1)
        trend=plane[:,x-1]-plane[:,x-2]+plane[:,x+1]-plane[:,x]
        jump=np.abs(gap)
        step=np.maximum(0,(8*jump-sign*trend*slope+4)//8)
        trim=np.minimum(step,np.minimum(jump,np.maximum(cut-jump,0)))
        for k in range(radius):
            correction=(sign*amp*trim*((radius-k)*256//radius)+4096)//8192
            plane[:,x-1-k]=(plane[:,x-1-k]+correction).clip(0,255)
            plane[:,x+k]=(plane[:,x+k]-correction).clip(0,255)
def reference(raw):
    out=raw.astype(np.int32)
    y=out[:854*480].reshape(480,854)
    uv=out[854*480:].reshape(2,240,427)
    for q in (y,y.T):axis(q,16,2,32,14,1)
    for p in uv:
        for q in (p,p.T):axis(q,8,3,48,14,1)
    pad=np.pad(y,1,mode='edge')
    avg=(sum(pad[j:j+480,k:k+854] for j in range(3)for k in range(3))+4)//9
    y[:]=(y+((y-avg+1)//2).clip(-12,12)).clip(0,255)
    return out.astype(np.uint8)
def main():
    assert DEFAULT==(2,32,14,1,48,1,8,12)
    rng=np.random.default_rng(545303);n=854*480*3//2
    f=Filter()
    samples=[np.full(n,k,np.uint8)for k in (0,16,128,235,255)]
    for ub in (24,32,48,128,256):
        src=rng.integers(ub,size=n,dtype=np.uint8)
        samples.append(src)
        repeated=src.copy()
        for p in repeated[854*480:].reshape(2,240,427):
            p[:]=p[::8].repeat(8,axis=0)
        samples.append(repeated)
    for sample in samples:
        source=sample.copy()
        observed=f.apply(sample)
        expected=reference(source)
        assert np.array_equal(expected,observed)
        assert np.array_equal(sample,source)
    print('PASS',len(samples),'full I420 cases,',n*len(samples),'bytes')
if __name__=='__main__':main()
