"""Exhaustive offline luma block search on verified B board streams, no hardware."""
import csv
import ctypes as c
import hashlib
import json
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

HERE=Path(__file__).resolve().parent
EXP=HERE.parents[1]
FF=Path(sys.executable).with_name("ffmpeg")
W,H,CW,CH=854,480,896,512
BLOCKS=((W+15)//16)*(H//16)
M=[("fixed",0,1)]+[(f"all{r}",r,1) for r in (1,2,4,8,16)] + [
    (f"even{r}",r,2) for r in (2,4,8,16)]+[("aligned16",16,16),("diamond4",4,2)]
F=("sad","legal_candidates","win_blocks","clear_blocks","gated_sad","blocks")
VERIFY=json.loads((EXP/"review/board-last.json").read_text())
KERNEL=c.CDLL(str(HERE/"build/search.so")).search_luma
KERNEL.argtypes=[c.c_void_p,c.c_void_p,c.c_void_p]
KERNEL.restype=None


def sha(path):
    with path.open("rb") as f: return hashlib.file_digest(f,"sha256").hexdigest()


def write(name,rows):
    with (HERE/name).open("w",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def verify_values(xt,y):
    # Independent scalar-in-displacement, vectorized-in-pixels reference.
    # All patches lie inside visible Y, including the 6-column right edge.
    hist=[]
    x=np.arange(0,W,16)
    y0=np.arange(0,H,16)
    for name,r,step in M:
        best=np.full((H//16,len(x)),2**30,dtype=np.int64)
        candidates=0
        for dy in range(-r,r+1,step):
            for dx in range(-r,r+1,step):
                if name=="diamond4" and abs(dx)+abs(dy)>4: continue
                shifted=np.roll(y[:H,:W],(-dy,-dx),axis=(0,1))
                err=np.abs(xt.astype(np.int16)-shifted)
                cost=np.add.reduceat(np.add.reduceat(err,y0,axis=0),x,axis=1)
                y_ok=(y0+dy>=0)&(y0+dy+16<=H)
                x_ok=(x+dx>=0)&(np.minimum(x+16,W)+dx<=W)
                valid=y_ok[:,None] & x_ok[None,:]
                candidates+=int(valid.sum())
                best[valid]=np.minimum(best[valid],cost[valid])
        if r==0: fixed=best.copy()
        wins=fixed>best
        clear=fixed-best>=16*np.minimum(16,W-x)
        hist.append([best.sum(),candidates,wins.sum(),clear.sum(),np.where(clear,best,fixed).sum(),best.size])
    return np.array(hist,dtype=np.uint64)


def search(src,last):
    result=np.zeros((len(M),len(F)),dtype=np.uint64)
    assert src.shape==(H,W) and last.shape==(CH,CW)
    assert src.flags.c_contiguous and last.flags.c_contiguous
    KERNEL(src.ctypes.data,last.ctypes.data,result.ctypes.data)
    assert (result[:,5]==BLOCKS).all()
    assert int(result[0,0])==int(np.abs(src.astype(np.int16)-last[:H,:W]).sum())
    assert (result[:,0]<=result[:,4]).all() and (result[:,4]<=result[0,0]).all()
    assert (result[1:6,0]<=result[0:5,0]).all() and (result[7:10,0]<=result[6:9,0]).all()
    return result


def decode(idx):
    scene=f"B-480p30/{idx}"
    record=VERIFY["groups"]["board"]["reports"][scene]
    path=EXP/"evidence/board"/scene
    desc=json.loads((path/"encode.json").read_text())
    native=EXP/f"work/{idx}-480p30-30.i420"
    assert record["pictures"]==30 and record["keys"]==1
    assert desc["source_frames"]==list(range(30)) and desc["live"] is False
    assert sha(native)==desc["native_sha256"]
    assert sha(path/"stream.obu")==record["obu_sha256"]==desc["obu_sha256"]
    assert sha(path/"stream.csv")==record["trace_sha256"]==desc["trace_sha256"]
    data=np.fromfile(native,dtype=np.uint8).reshape(30,-1)[:,:W*H].reshape(30,H,W)
    coded=subprocess.check_output([FF,"-hide_banner","-nostdin","-v","error","-xerror",
        "-threads","1","-filter_threads","1","-c:v","libdav1d","-f","obu","-i",path/"stream.obu",
        "-fps_mode","passthrough","-pix_fmt","yuv420p","-threads","1","-f","rawvideo","-"])
    assert len(coded)==30*CW*CH*3//2
    assert hashlib.sha256(coded).hexdigest()==record["decoded_sha256"]
    previous=np.frombuffer(coded,np.uint8).reshape(30,-1)[:,:CW*CH].reshape(30,CH,CW)
    return desc,data,previous


def rows(result,scene,name,frames):
    base=int(result[0,0])
    for k,(mode,r,step) in enumerate(M):
        sums=dict(zip(F,map(int,result[k])))
        gain=lambda value:round(100*(base-value)/base,5) if base else 0
        yield dict(scene=scene,name=name,pictures=frames,mode=mode,radius=r,step=step,
            candidates=13 if mode=="diamond4" else (2*r//step+1)**2,
            **sums,mae=round(sums["sad"]/(W*H*frames),6),reduction_pct=gain(sums["sad"]),
            gated_reduction_pct=gain(sums["gated_sad"]),strict_win_pct=round(100*sums["win_blocks"]/sums["blocks"],5),
            clear_pct=round(100*sums["clear_blocks"]/sums["blocks"],5))


def main():
    assert __debug__ and VERIFY["status"]=="PASS" and not VERIFY["issues"]
    assert sha(FF)==VERIFY["ffmpeg_sha256"]
    full=[]; scenes=[]; sums=np.zeros((len(M),len(F)),np.uint64)
    for i in range(1,17):
        idx=f"{i:02d}"
        desc,current,recon=decode(idx)
        block_sum=np.zeros_like(sums)
        for t in range(1,30):
            measured=search(current[t],recon[t-1])
            if t==1 and i==1:
                np.testing.assert_array_equal(measured,verify_values(current[t],recon[t-1]))
            block_sum+=measured
            full.extend([dict(frame=t,**row) for row in rows(measured,idx,desc["name"],1)])
        sums+=block_sum
        scenes.extend(rows(block_sum,idx,desc["name"],29))
        print(idx,desc["name"],"SAD",block_sum[:,0],flush=True)
    write("frames.csv",full)
    write("clips.csv",scenes)
    summary=list(rows(sums,"all","16 benchmark clips",16*29))
    for row in summary:
        values=np.array([s["reduction_pct"] for s in scenes if s["mode"]==row["mode"]])
        row.update(mean_clip_pct=round(float(values.mean()),5),median_clip_pct=round(float(np.median(values)),5),
                   min_clip_pct=values.min(),max_clip_pct=values.max())
    write("summary.csv",summary)
    print("PASS all 16 native and decoded digests. All windows cross-checked with NumPy for Bando frame 1.")
if __name__=="__main__":
    main()
