"""Run one quantizer variant with the parent benchmark's input and score format."""
from pathlib import Path
import sys, json, time, subprocess, csv, struct, argparse
from encode import packet,budget_for
from quant_search import STEPS
here=Path(__file__).resolve().parent
sys.path.insert(0,str(here.parent))
from sweep import E,SCENES,GEOM,source,sha,run,prepare

def trial(i,q,h):
    src=prepare(i,h,30,30)
    w=GEOM[h]
    out=E/f'q{q}'/f'A-{h}p30'/i
    out.mkdir(exist_ok=True,parents=True)
    if (out/'encode.json').exists():return 'cached '+str(out)
    t=time.perf_counter()
    binary=here/f'build/quant/{q}/obj/Vfpv_a'
    trace=out/'stream.tiles'
    # The existing C++ switch value 160 selects coarse, whose coefficients
    # in this independently built model are actually the trial quantizer's.
    cmd=[str(binary),str(src),str(w),str(h),str(budget_for(30)),'160',str(trace)]
    subprocess.run(cmd,check=True)
    obu=out/'stream.obu'
    meta=out/'stream.csv'
    with trace.open('rb') as r,obu.open('wb') as f,meta.open('w') as g:
        writer=csv.writer(g)
        writer.writerow(('frame','bytes','cycles','first_byte_cycle','q','tile_bytes','tile_budget'))
        for j in range(30):
            n,ticks,first=struct.unpack('<III',r.read(12))
            tile=r.read(n)
            assert n and len(tile)==n
            pkt=packet(tile,w,h,q)
            writer.writerow((j,len(pkt),ticks,first,q,n,budget_for(30)))
            f.write(pkt)
        assert not r.read(1)
    m=dict(scene=i,name=SCENES[i],source=str(source(i)[0]),start=source(i)[1],timeline=30,arch='A',
        height=h,width=w,fps=30,source_frames=list(range(30)),native_sha256=sha(src),
        adapter=sha(Path(__file__)),simulator=sha(binary),cmd=cmd,q=q,variation='simulation-only quantizer',
        wall_s=time.perf_counter()-t,kbps=obu.stat().st_size*.008,obu_sha256=sha(obu),trace_sha256=sha(meta))
    (out/'encode.json').write_text(json.dumps(m,indent=2))
    return f"{i} {q} {h} {m['kbps']:.2f} kb/s"

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--q',type=int,default=240,choices=list(STEPS)[1:])
    p.add_argument('--height',type=int,default=540,choices=list(GEOM))
    p.add_argument('-j',type=int,default=2)
    a=p.parse_args()
    run([(i,a.q,a.height) for i in SCENES],trial,a.j)
