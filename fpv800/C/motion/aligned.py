"""Supplementary software sweeps for vectors preserving constant 8x8 chroma."""
import csv
import numpy as np
from measure import HERE,M,W,H,decode,write

def sweeps(src,last):
    # Block-aligned candidates avoid fractional and mixed-chroma prediction.
    # Reference is still the *measured B decode*, even after a vector wins.
    src=np.pad(src.astype(np.int16),((0,0),(0,10)))
    last=last[:H,:].astype(np.int16)
    best=np.full((30,54),65536,np.int32)
    for rad in range(5):
        for j in range(-rad,rad+1):
            for i in range(-rad,rad+1):
                if max(abs(i),abs(j))!=rad: continue
                l=max(0,-i); r=54 if i<=0 else 53-i
                t=max(0,-j); b=min(30,30-j)
                err=np.abs(src[t*16:b*16,l*16:r*16]-last[(t+j)*16:(b+j)*16,(l+i)*16:(r+i)*16])
                if i<=0:err[:,-10:]=0
                vals=err.reshape(b-t,16,r-l,16).sum(axis=(1,3),dtype=np.int32)
                target=best[t:b,l:r]
                np.minimum(target,vals,out=target)
        if not rad: base=best.copy()
        else: yield rad*16,base,best


def main():
    with (HERE/"frames.csv").open() as f:
        oracle={(r["scene"],int(r["frame"])):r for r in csv.DictReader(f) if r["mode"]=="aligned16"}
    minima=(0,1,2,4,8,16)
    totals={(r,g):np.zeros(4,np.int64) for r in (16,32,48,64) for g in minima}
    count=16*np.minimum(16,W-np.arange(0,W,16))
    for i in range(1,17):
        name=f"{i:02d}"
        desc,current,recon=decode(name)
        for t in range(1,30):
            for rad,base,best in sweeps(current[t],recon[t-1]):
                saved=base-best
                if rad==16:
                    truth=oracle[name,t]
                    assert best.sum()==int(truth["sad"])
                for gate in minima:
                    wins=(saved>0)&(saved>=count*gate)
                    cost=np.where(wins,best,base).sum()
                    if rad==16 and gate==1:
                        assert cost==int(truth["gated_sad"]) and wins.sum()==int(truth["clear_blocks"])
                    totals[rad,gate]+=np.array([base.sum(),cost,wins.sum(),best.size],np.int64)
        print("PASS aligned",name,flush=True)
    rows=[]
    for (rad,gate),(base,cost,wins,n) in totals.items():
        rows.append(dict(radius=rad,candidates=(2*rad//16+1)**2,gain_per_sample=gate,blocks=n,
                         changed=wins,changed_pct=round(wins/n*100,5),mean_moved_per_frame=round(wins/464,4),
                         base_sad=base,gated_sad=cost,reduction_pct=round((base-cost)/base*100,5)))
    write("aligned.csv",rows)


if __name__=="__main__":
    main()
