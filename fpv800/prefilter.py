"""An optional luma low pass after native preparation. Does not alter benchmark sources."""
from sweep import *
import cv2
import sweep
cv2.setNumThreads(1)
def filtered(idx,h,rate,n):
    assert rate==30 and n==30
    p=path(idx,h,rate,n)
    q=p.with_suffix('.soft.i420')
    u=GEOM[h]*h
    a=np.fromfile(p,np.uint8).reshape(n,u*3//2)
    for f in a:
        y=f[:u].reshape(h,GEOM[h])
        y[:]=cv2.GaussianBlur(y,(5,5),1.0)
    a.tofile(q)
    return q
if __name__=='__main__':
    sweep.prepare=filtered
    run([('B',i,h,30,30,[],'prefilter') for i in SCENES for h in (360,480)],one,4)
