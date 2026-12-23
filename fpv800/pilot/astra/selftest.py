"""Integer I420 oracle and fixed-mode equivalence, independent of codec and radio."""
import numpy as np
from receiver import Filter, Frozen, CURRENT, MILD, TRACK, GROUPS, PARAMS, HERE
import hashlib,json
H,W=480,854
L=H*W
def oracle(x,mode,cut):
    y=x[:L].reshape(H,W).astype(np.int32)
    c=x[L:].reshape(2,H//2,W//2).astype(np.int32)
    contacts=0
    for plane,sz,r in ((y,16,4),(c[0],8,3),(c[1],8,3)):
        for q in (plane,plane.T):
            # Process every disjoint boundary in this orientation once.
            i=np.arange(sz,q.shape[1]-r+1,sz)
            gap=q[:,i]-q[:,i-1]
            sign=np.where(gap<0,-1,1)
            trend=q[:,i+1]-q[:,i]+q[:,i-1]-q[:,i-2]
            if sz==16:
                def blocks(a):
                    if len(a)%4:a=np.vstack((a[:-2],np.repeat(a[-2:],2,axis=0)))
                    return a.reshape(-1,4,len(i))
                l=blocks(q[:,i-1]);u=blocks(q[:,i])
                delta=u-l
                texture=np.sum(abs(l-blocks(q[:,i-2]))+abs(u-blocks(q[:,i+1])),axis=1)
                along=(abs(np.diff(l,axis=1))+abs(np.diff(u,axis=1))).sum(axis=1)
                mag=abs(delta).sum(axis=1)
                coherent=abs(delta.sum(axis=1))
                t=4*cut
                pick=(texture>=t,mag>=t,texture+along>=t,coherent>=t,along>=t,
                      (mag>=t)&(texture+along>=32),(texture+along>=t)&(mag>=32),texture+along<t)[mode]
                contacts+=int(pick.sum())
                mask=pick.repeat(4,axis=0)[:len(q)]
                bound,amp,slope=[np.where(mask,x,y)for x,y in zip(MILD[1:4],CURRENT[1:4])]
            else:bound,amp,slope=48,14,1
            force=np.maximum(0,np.minimum(np.minimum(abs(gap),bound-abs(gap)),(8*abs(gap)-sign*slope*trend+4)//8))*sign*amp
            for k in range(r):
                d=(force*((r-k)*256//r)+4096)//8192
                q[:,i+k]=np.clip(q[:,i+k]-d,0,255)
                q[:,i-k-1]=np.clip(q[:,i-k-1]+d,0,255)
    a=np.pad(y,1,mode='edge')
    avg=(sum(a[r:r+H,k:k+W] for r in range(3) for k in range(3))+4)//9
    y=np.clip(y+np.clip(((y-avg)*12+8)//16,-20,20),0,255)
    return np.concatenate((y.ravel(),c.ravel())).astype(np.uint8),contacts
def test():
    rng=np.random.default_rng(777)
    total=exact=0
    h=hashlib.sha256()
    cases=[(mode,lim)for mode in range(8)for lim in (4,18)]+[PARAMS[8:]]
    filters=[Filter(params=CURRENT+cfg)for cfg in cases]
    mild=Filter(params=CURRENT+(1,0)); steep=Filter(params=CURRENT+(1,2048))
    a=Frozen(params=MILD);b=Frozen(params=CURRENT)
    for high in (1,16,32,128,256):
        for flat in (True,False):
            x=rng.integers(0,high,3*L//2,dtype=np.uint8)
            if flat:
                y=x[:L].reshape(H,W)
                y[:]=y[::16,::16].repeat(16,axis=0).repeat(16,axis=1)[:H,:W]
                for uv in x[L:].reshape(2,240,427):uv[:]=uv[::8].repeat(8,axis=0)
            source=x.copy()
            assert mild.apply(x)==a.apply(x) and mild.mild_count==GROUPS
            assert steep.apply(x)==b.apply(x) and steep.mild_count==0
            exact+=2
            for f,cfg in zip(filters,cases):
                actual=f.apply(x)
                ref,count=oracle(source,*cfg)
                assert np.array_equal(actual,ref),(cfg,high,flat)
                assert count==f.mild_count
                h.update(actual);total+=1
            assert np.array_equal(x,source)
    for args in (dict(w=480),dict(params=CURRENT+(8,8)),dict(params=CURRENT+(1,-1))):
        try:Filter(**args)
        except ValueError:pass
        else:raise AssertionError(args)
    for value in [actual,b'x']:
        try:f.apply(value)
        except ValueError:pass
        else:raise AssertionError('invalid input accepted')
    return dict(cases=total,bytes=total*L*3//2,baseline_matches=exact,groups=GROUPS,digest=h.hexdigest())
if __name__=='__main__':
    assert __debug__
    d=test()
    print('PASS',d)
    (HERE/'oracle.json').write_text(json.dumps(d,indent=2)+'\n')
