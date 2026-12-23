"""Separate integer reference for the fixed display and tracking filters."""
from pathlib import Path
import sys
import numpy as np
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
sys.path.insert(0,str(ROOT/'again/terra'))
from receiver import Filter
from settings import PARAMS,TRACK

def oracle(buf,cfg):
    r,cut,amp,slope,chroma,local,boost,cap=cfg
    assert r in (0,4) and local==1 and chroma in (0,48)
    dst=buf.astype(np.int32)
    y=dst[:854*480].reshape(480,854)
    u,v=dst[854*480:].reshape(2,240,427)
    for plane,sz,width,c,gain,k in ((y,16,r,cut,amp,slope),(u,8,3,chroma,14,1),(v,8,3,chroma,14,1)):
        if c==0:continue
        for q in (plane,plane.T):
            for x in range(sz,q.shape[1]-width+1,sz):
                gap=q[:,x]-q[:,x-1]
                mag=abs(gap);sign=np.where(gap<0,-1,1)
                trend=q[:,x+1]-q[:,x]+q[:,x-1]-q[:,x-2]
                edge=np.maximum(0,(8*mag-k*sign*trend+4)//8)
                correction=np.minimum(np.minimum(edge,mag),np.maximum(c-mag,0))*sign*gain
                for j in range(width):
                    tap=(correction*((width-j)*256//width)+4096)//8192
                    q[:,x-1-j]=np.clip(q[:,x-1-j]+tap,0,255)
                    q[:,x+j]=np.clip(q[:,x+j]-tap,0,255)
    a=np.pad(y,1,mode='edge')
    avg=(sum(a[j:j+480,k:k+854]for j in range(3)for k in range(3))+4)//9
    lift=np.clip(((y-avg)*boost+8)//16,-cap,cap)
    y[:]=np.clip(y+lift,0,255)
    return dst.astype(np.uint8)
def main():
    gen=np.random.default_rng(81361)
    size=854*480*3//2
    profiles=[PARAMS,TRACK]
    filters=[Filter(params=cfg)for cfg in profiles]
    cases=0
    for high in (1,16,32,34,48,64,96,128,232,256):
        sample=gen.integers(0,high,size,np.uint8)
        for repeat in (False,True):
            if repeat:
                for q in sample[854*480:].reshape(2,240,427):
                    q[:]=q[::8].repeat(8,axis=0)
            orig=sample.copy()
            for f,cfg in zip(filters,profiles,strict=True):
                actual=f.apply(sample)
                assert np.array_equal(actual,oracle(orig,cfg))
                assert np.array_equal(sample,orig)
                cases+=1
    print('PASS',cases,'frames',size*cases,'bytes')
if __name__=='__main__':main()
