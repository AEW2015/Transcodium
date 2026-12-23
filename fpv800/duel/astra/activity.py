"""Small training-only check of an integer activity signal. No labels used at runtime."""
from pathlib import Path
import csv
import numpy as np
here=Path(__file__).resolve().parent
root=here.parents[1]
W,H=854,480
def features(y):
    y=y.astype(np.int16)
    X,Y=np.s_[4:W-4:8],np.s_[4:H-4:8]
    delta=y[Y,X]-((y[Y,0:W-8:8]+y[Y,8:W:8]+y[0:H-8:8,X]+y[8:H:8,X]+2)>>2)
    return [float(np.minimum(abs(delta),cap).mean()) for cap in (255,16,24)]
def rows():
    for idx,n in [('01',1350),('02',900)]:
        movie=np.memmap(root/'work'/f'{idx}-480p30-{n}.i420','u1','r',shape=(90,H*3//2,W))
        for k in range(0,90,3):
            yield idx,k,*features(movie[k,:H])
if __name__=='__main__':
    records=list(rows())
    with (here/'activity.csv').open('w') as f:
        out=csv.writer(f)
        out.writerow(['scene','frame','mean_abs','cap16','cap24'])
        out.writerows(records)
    for idx in ('01','02'):
        print(idx,np.round(np.percentile([r[2:] for r in records if r[0]==idx],[0,10,50,90,100],axis=0),2))
