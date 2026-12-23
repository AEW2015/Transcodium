"""Validate three consecutive GOPs. Include the Bando cut at input 450, away from a key."""
from sweep import *
import sweep
offset=405
def window(i):
    p,start=source(i)
    return p,offset
sweep.source=window
def task(i,a,h):
    return one(a,i,h,30,90,[],'extended')
if __name__=='__main__':
    run([(i,h,30,90) for i in SCENES if i!='cam' for h in (480,360)],prepare,2)
    run([(i,a,h) for i in SCENES if i!='cam' for a in ('B','A') for h in (480,360)],task,4)
