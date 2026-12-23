"""Accelerated trials drive H ingress at codec rate, replace only the PCIe requester."""
import argparse,os,sys,json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tune as t
HERE=t.HERE
BASE=t.Trial
class Trial:
    def __init__(self,w,h,mode):
        from filtertest import New
        assert mode.startswith('fast-')
        name=mode[5:]
        self.real=New(w,h,name) if name.startswith('x') else BASE(w,h,name)
    def apply(self,raw):
        return self.real.apply(raw)
if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('modes',nargs='+')
    parser.add_argument('--scene',nargs='+',default=['01','02'])
    parser.add_argument('--start',type=int,default=0)
    parser.add_argument('-n',type=int,default=20)
    parser.add_argument('-j',type=int,choices=range(1,6),default=4)
    a=parser.parse_args()
    t.BIN=HERE/'fast/build/obj/Vfast'
    t.Trial=Trial
    with ThreadPoolExecutor(a.j) as pool:
        list(pool.map(t.run,[('fast-'+name,idx,a.start,a.n,854,480) for idx in a.scene for name in a.modes]))
