"""Image-only deterministic synthetic camera-motion and blank controls."""
import json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
import cv2 as cv
import numpy as np
from pilot.astra.motion import paired,estimate
from vision.score import H,W,tracks
rng=np.random.default_rng(1001)
image=cv.GaussianBlur(rng.integers(10,242,(H,W),dtype=np.uint8),(11,11),1.8)
for x,y in rng.integers(0,[W,H],(200,2)):
    cv.circle(image,(x,y),rng.integers(2,15).item(),int(rng.integers(0,255)),-1)
items={}
for name,angle,dx in [('blank',0.,0),('static',0.,0),('flight',.72,-15),('long',.15,42)]:
    seq=[]
    for i in range(11):
        m=cv.getRotationMatrix2D((W*.5,H*.5),angle*i,1.)
        m[0,2]+=dx*i
        seq.append(cv.warpAffine(image,m,(W,H)) if name!='blank' else np.zeros_like(image))
    mat=estimate(seq[0],seq[1],'similarity')
    output=[cv.GaussianBlur(y,(5,5),.7) for y in seq]
    if name=='blank':assert mat is None
    else:
        ideal=cv.getRotationMatrix2D((W*.5,H*.5),angle,1.)
        ideal[0,2]+=dx
        assert mat is not None and np.max(np.abs(mat-ideal))<.45,mat
    p,s,t0,t1=paired(seq,output)
    assert p==tracks(seq,output)
    assert p['track_ref']==s['track_ref'] and p['track_found']==s['track_found']
    assert 0<=s['track_match']<=s['track_found']<=s['track_ref']
    assert len(t1['step_ns'])==10 and all(v==a+b for v,a,b in zip(t1['step_ns'],t1['coarse_ns'],t1['lk_ns'],strict=True))
    items[name]=dict(plain=p,motion=s,active=sum(t1['used']))
    print(name,items[name])
Path('motion_test.json').write_text(json.dumps(items,sort_keys=True,indent=2)+'\n')
