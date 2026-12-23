"""Run a blinded content policy on native sources, never pass scene ID or time to policy."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import tune as t
import candidate_input as control

class PolicyAdapter:
    def __init__(self,w,h,mode):
        _,trial=mode.split('-',1)
        if trial=='base':
            self.real=t.Original(w,h,'raw')
        elif trial=='final':
            from policy import Policy
            self.real=Policy(w,h)
        else:self.real=control.Candidate(w,h,trial)
    def apply(self,raw):
        return self.real.apply(memoryview(raw).toreadonly())

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('modes',nargs='+')
    parser.add_argument('--scene',nargs='+',default=['01','02'])
    parser.add_argument('--start',type=int,default=0)
    parser.add_argument('-n',type=int,default=30)
    parser.add_argument('-j',type=int,choices=range(1,6),default=4)
    parser.add_argument('--full-requester',action='store_true')
    a=parser.parse_args()
    t.Original=t.Trial
    t.Trial=PolicyAdapter
    if not a.full_requester:
        t.BIN=t.HERE/'fast/build/obj/Vfast'
    code='dma' if a.full_requester else 'axi'
    with ThreadPoolExecutor(a.j) as pool:
        list(pool.map(t.run,[(code+'-'+name,idx,a.start,a.n,854,480) for idx in a.scene for name in a.modes]))
