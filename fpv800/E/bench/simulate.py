"""Run a complete LPC7 RTL requester on native sources with no reference in the host transaction."""
import sys,subprocess,csv,json,time,os,tempfile,argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from E.verify.check_last import validate
from E import lpc7e as c
from sweep import E,SCENES,path,GEOM,source,sha

def run(job):
    a,sim,h,idx,*modes=job
    gain=modes[0] if modes else 0
    assert not modes or (a in ("F","H") and 1<=gain<=255)
    from E import lpc7e as c
    if a=='F':from F import lpc7f as c
    if a=='H':from H import lpc7h as c
    if a=='K':from J.ddr import lpc7k as c
    if a=='J':from J import lpc7j as c
    clock=250/3 if 'shared-' in str(sim) or a in 'JK' else 150
    group=f'rtl{a}-shared' if clock<100 else f'rtl{a}'
    if gain:group+=f'-mv{gain}'
    out=E/group/f'{a}-{h}p30'/idx
    out.mkdir(exist_ok=True,parents=True)
    if (out/'encode.json').is_file():
        previous=json.loads((out/'encode.json').read_text())
        assert previous['binary_sha256']==sha(sim)
        return
    native=path(idx,h,30,30)
    w=GEOM[h]
    assert sha(native)==json.loads((E/'sim'/f'B-{h}p30'/idx/'encode.json').read_text())['native_sha256']
    src,start=source(idx)
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        folder=Path(tmp)
        cmd=[sim];refs=[];checks=[]
        ids=[c.frame_id((gain<<48)|((17 if idx=='cam' else int(idx))<<24)|j,w,h,30,j==0) for j in range(30)]
        with native.open('rb') as f:
            for j,fid in enumerate(ids):
                ip=folder/f'{j}.tiled'
                ip.write_bytes(c.pack(f.read(w*h*3//2),w,h))
                cmd.extend((ip,folder/f'{j}.env',hex(fid),'0'))
            assert not f.read(1)
        tic=time.monotonic()
        p=subprocess.run(cmd,capture_output=True,text=True,timeout=1200)
        elapsed=time.monotonic()-tic
        (out/'simulation.log').write_text(p.stderr+p.stdout)
        assert not p.returncode,(idx,h,p.stderr[-520:],p.stdout[-240:])
        lines=iter(p.stderr.strip().splitlines());rows=[]
        with (out/'stream.obu').open('wb') as stream:
            for j,fid in enumerate(ids):
                packet,check=c.parse_checked((folder/f'{j}.env').read_bytes(),fid)
                refs.append(folder/f'{j}.env.last');checks.append(check)
                stream.write(packet)
                stats={}
                for token in (('AXI','PASS') if a in 'GHK' else ('PASS',)):
                    mark,tag,*data=next(lines).split()
                    assert mark==token and int(tag,16)==fid
                    stats.update({k:int(v) for k,v in zip(data[::2],data[1::2])})
                if a in 'GHK':
                    n=((w+63)//64)*((h+63)//64)*136
                    assert stats['verified']==stats['written']==n and stats['prior']==(n if j else 0)
                    assert stats['generation']==j+1
                rows.append(dict(frame=j,frame_id=fid,bytes=len(packet),last_check128=check,key=int(j==0),q=160,
                                requests=1,read_bytes=0,write_bytes=0,ready_ms=stats.pop('cycles')/250000.,**stats))
        assert not list(lines)
        verification=validate(out/'stream.obu',w,h,checks,reference=refs)
        with (out/'stream.csv').open('w') as f:
            writer=csv.DictWriter(f,fieldnames=rows[0])
            writer.writeheader();writer.writerows(rows)
        kbps=.008*sum(x['bytes'] for x in rows)
        result=dict(arch=a,axi_mhz=clock if a in 'GHK' else None,scene=idx,timeline=30,height=h,width=w,fps=30,evidence='Full LPC7 Verilator with modeled PCIe and clock cycles',
            gain_code=gain,live=False,name=SCENES[idx],native_sha256=sha(native),source=str(src),start=start,source_frames=list(range(30)),
            trace_sha256=sha(out/'stream.csv'),binary_sha256=sha(sim),kbps=kbps,sim_wall_s=elapsed,
            actual_fps=30*1000/sum(x['ready_ms'] for x in rows),**verification)
        (out/'encode.json').write_text(json.dumps(result,indent=1))
    print(a,h,idx,round(kbps,2),round(elapsed,1),flush=True)
if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('arch');ap.add_argument('sim',type=Path)
    ap.add_argument('-j',type=int,default=3);ap.add_argument('--height',type=int,nargs='+',default=[480,360])
    ap.add_argument('--modes',type=int,nargs='+')
    args=ap.parse_args()
    with ThreadPoolExecutor(args.j) as pool:
        if args.modes:
            list(pool.map(run,[(args.arch,args.sim,h,i,v) for i in list(SCENES)[:-1] for v in args.modes for h in args.height]))
        else:list(pool.map(run,[(args.arch,args.sim,h,i) for i in SCENES for h in args.height]))
