#!/usr/bin/env python3
"""Rank cut-free windows by apparent motion in 30 fps luma thumbnails."""
from pathlib import Path
import argparse,csv
import numpy as np
import cv2

def analyze(path, length):
    cv2.setNumThreads(1)
    f=np.memmap(path,'u1','r').reshape(-1,180,320)
    dis=cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_ULTRAFAST)
    data=[]
    for a,b in zip(f,f[1:]):
        mad=cv2.absdiff(a,b).mean()
        # Spatial median discounts isolated moving objects. Convert to 1080p pixels.
        optical=dis.calc(a,b,None)
        disp=cv2.magnitude(optical[:,:,0],optical[:,:,1])[10:-10:3,10:-10:3]*6
        data.append((float(np.median(disp)),mad,float(b.std()),float(b.mean())))
    val=np.array(data)
    np.savetxt(path.with_suffix('.motion.csv'),val,fmt='%.6f',delimiter=',',header='flow_px,mad,sd,luma',comments='')
    windows=[]
    for i in range(90,len(f)-length-90,15):
        v=val[i:i+length-1]
        fc,delta,contrast,br=v.T
        # Avoid fades, titles at the ends, cuts, near-static and visibly frozen windows.
        if delta.max()>max(25,3.5*delta.mean()) or contrast.min()<11 or br.min()<22:continue
        if delta.mean()<1.0 or np.mean(delta<.05)>.27:continue
        if abs(np.diff(br)).max()>9 or np.ptp(br)>44:continue
        windows.append([i,i/30,fc.mean(),delta.mean(),delta.max(),contrast.mean(),np.mean(delta<.05)])
    windows.sort(key=lambda x:x[2])
    with path.with_suffix('.windows.csv').open('w') as o:
        w=csv.writer(o,lineterminator='\n')
        w.writerow(['start','seconds','mean_spatial_median_flow_px','mad','peak_mad','contrast','repeated_fraction'])
        w.writerows(windows)
    for label,items in [('slow',windows),('fast',reversed(windows))]:
        chosen=[]
        for v in items:
            if all(abs(v[0]-p)>=length for p in chosen):
                print(label,*(round(x,3) for x in v))
                chosen.append(v[0])
                if len(chosen)==5:break

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('luma',type=Path)
    p.add_argument('--frames',type=int,default=120)
    a=p.parse_args()
    analyze(a.luma,a.frames)
