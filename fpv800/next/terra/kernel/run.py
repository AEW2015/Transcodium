"""Regenerate a short CDEF prefix in a temporary folder, validate, then test
the separate 8×8 RTL kernel before the temporary LAST records are removed.
"""
from pathlib import Path
import argparse,sys,subprocess,json
HERE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(HERE))
import experiment as ex
orig=ex.validate
def run(stream,w,h,checks,reference):
    proof=orig(stream,w,h,checks,reference=reference)
    exe=HERE/'build/kernel/obj/Vcdef8'
    cmd=[exe,str(args.preset)]
    for f in reference:cmd.extend([f.with_suffix('.last'),f])
    stats=json.loads(subprocess.check_output(cmd,cwd=stream.parent,timeout=300))
    assert stats['patches']==7168*args.n
    assert stats['nominal_cycles']*stats['patches']+stats['input_gaps']+stats['output_stalls']==stats['total_cycles'],stats
    assert stats['changed_blocks16']>0 and stats['output_stalls']>0 and stats['border_patches']>0
    stats.update(sha256=ex.sha(exe),**proof)
    (stream.parent.parent/'kernel.json').write_text(json.dumps(stats,indent=2))
    print(json.dumps(stats),flush=True)
    return proof
if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('--preset',type=int,default=51)
    ap.add_argument('-n',type=int,default=5)
    ap.add_argument('--scene',choices=['01','02'],default='01')
    args=ap.parse_args()
    ex.validate=run
    ex.run(('mixcdef',args.scene,args.n,5,9,args.preset,1))
