"""Force block-grid translations, scene changes, repetitive choices, and dense mode changes through LPC7 RTL."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import sys,subprocess,tempfile,json
import numpy as np
from requester_capture import c,BUILD,SIM,fixed_source,WORK
from check_last import validate
HERE=Path(__file__).resolve().parent
def run(entry):
    w,h,code,pattern=entry
    n=10
    size=w*h*3//2
    gen=np.random.default_rng(370924+h)
    def canvas(rows,cols):
        return gen.integers(20,225,(rows,cols),np.uint8)
    src=canvas((h+15)//16+2,(w+15)//16+2)
    modes=[(0,0),(0,1),(0,0),(1,0),(0,0),(1,1),(0,0),(1,-1),(0,0),(-1,-1)]
    with tempfile.TemporaryDirectory(dir=BUILD) as td:
        root=Path(td)
        cmd=[SIM];ids=[];paths=[]
        for j,(dy,dx) in enumerate(modes):
            if pattern=='tiles':
                yy,xx=np.indices((src.shape[0]-2,src.shape[1]-2))
                if j==0:yy,xx=yy+1,xx+1
                else:
                    yy+=gen.integers(0,3,yy.shape)
                    xx+=gen.integers(0,3,xx.shape)
                blocks=src[yy,xx]
            else:blocks=src[1+dy:,1+dx:]
            image=np.repeat(np.repeat(blocks,16,0),16,1)[:h,:w]
            raw=image.tobytes()+bytes([128])*(w*h//2)
            if pattern=='native':
                with (WORK/f'01-{h}p30-90.i420').open('rb') as f:
                    f.seek((j+40)*size);raw=f.read(size)
            ip=root/f'{j}.tiled';op=root/f'{j}.env'
            ip.write_bytes(c.pack(raw,w,h))
            fid=c.frame_id(code<<48|j,w,h,30,j==0)
            ids.append(fid);paths.append(op)
            cmd.extend([ip,op,str(fid),'0'])
        out=subprocess.run(cmd,capture_output=True,text=True)
        if out.returncode:raise RuntimeError((entry,out.stdout[-360:],out.stderr[-364:]))
        obu=root/'stream.obu';checks=[];refs=[];sizes=[]
        with obu.open('wb') as f:
            for fid,path in zip(ids,paths):
                pkt,check=c.parse_checked(path.read_bytes(),fid)
                f.write(pkt);sizes.append(len(pkt));checks.append(check)
                refs.append(Path(str(path)+'.last'))
        report=validate(obu,w,h,checks,reference=refs)
        print(entry,sizes,flush=True)
        return dict(width=w,height=h,code=code,pattern=pattern,bytes=sizes,**report)
if __name__=='__main__':
    fixed_source()
    cases=[(w,h,code,pattern) for w,h in ((640,360),(854,480)) for code,pattern in [(1,'pan'),(1,'tiles'),(131,'tiles'),(255,'pan'),(0,'native'),(129,'native')]]
    with ThreadPoolExecutor(3) as pool:
        rows=list(pool.map(run,cases))
    (HERE/'motion.json').write_text(json.dumps(rows,indent=1))
