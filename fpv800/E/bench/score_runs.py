"""Offline dual-decoder, VMAF, SSIM, delivery and task scoring for each group."""
from pathlib import Path
import os,sys,multiprocessing as mp,argparse,concurrent.futures as ft
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
for v in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS'):os.environ[v]='1'
from D.bench.paired_score import job
from E.bench.stream_score import decode_memmap,measure_stream
from C.bench.evaluate import long_run,recompute
from totals import E,jread

def run(d):
    m=jread(d/'encode.json')
    if m['timeline']>90:
        if m['live']:recompute(d)
        return long_run(d,decode_memmap,measure_stream)
    return job(d)

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('groups',nargs='+')
    ap.add_argument('-j',type=int,default=3)
    ap.add_argument('--large',type=int,default=1)
    ap.add_argument('--raw-only',action='store_true')
    a=ap.parse_args()
    small=[];large=[]
    for g in a.groups:
        inputs=sorted((E/g).glob('*/*/encode.json'))
        assert inputs,g
        for meta in inputs:
            d=meta.parent
            if (d/'score.json').exists():continue
            (large if jread(meta)['timeline']>90 else small).append(d)
    # Place matching recordings together to share the OS file cache.
    large.sort(key=lambda folder:folder.name)
    for jobs,n in [(small,a.j),(large,a.large)]:
        if not jobs or not n:continue
        print(len(jobs),'scenes',n,'workers',flush=True)
        with ft.ProcessPoolExecutor(max_workers=n,mp_context=mp.get_context('spawn')) as pool:
            tasks={pool.submit(run,d):d for d in jobs}
            for task in ft.as_completed(tasks):
                print(tasks[task].parent.parent.name,task.result(),flush=True)
if __name__=='__main__':main()
