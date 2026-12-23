"""H ingress, independent AXI bus checks, exact dual-decoder LAST validation."""
from stress import pictures
from measure import HERE,FF,ROOT,KeyPolicy,Conditioner,BASE,RAW,w,h,size,sha
from strips import validate
from H.lpc7h import pack,frame_id,parse_checked
import json,subprocess,tempfile,sys
from pathlib import Path

def native(scene,n):
    ref=Path.home()/'Videos/certuspro-suite/unique/raw'/f'{scene}.i420'
    raw=subprocess.check_output([*BASE,*RAW,ref,'-vf',f'scale={w}:{h}:flags=lanczos,setsar=1','-frames:v',str(n),'-threads','1','-f','rawvideo','-'])
    cadence=KeyPolicy(period=90,auto_cut=True)
    opt=Conditioner()
    for i in range(n):
        src=raw[i*size:(i+1)*size]
        key=cadence.select((w,h),src)
        yield bytes([key,1])+bytes(opt.apply(src))
        cadence.accept((w,h),key)
def inspect(scene,n=5):
    core=HERE/'build/H15/obj/Vfast'
    with tempfile.TemporaryDirectory(dir=HERE/'build') as d:
        td=Path(d)
        command=[core]
        outs=[]
        for i,sample in enumerate(pictures() if scene=='stress' else native(scene,n)):
            key,gain=sample[:2]
            fid=frame_id((gain<<48)|(5<<44)|(15<<40)|i,w,h,30,key)
            src=td/(str(i)+'.in')
            src.write_bytes(pack(sample[2:],w,h)[:287744*4])
            dest=td/(str(i)+'.out')
            command.extend([src,dest,str(fid),'0'])
            outs.append((dest,fid))
        result=subprocess.run(command,capture_output=True)
        if result.returncode:
            print(result.stdout[-500:],result.stderr[-900:])
            raise SystemExit(result.returncode)
        meta={}
        for line in result.stderr.decode().splitlines():
            kind,xid,*fields=line.split()
            row=meta.setdefault(xid,{})
            for k,v in zip(fields[::2],fields[1::2],strict=True):row[k]=int(v)
        checks=[];refs=[]
        stream=td/'tile.obu'
        with stream.open('wb') as f:
            for dest,fid in outs:
                key=(fid>>61)&1
                obu,hsh=parse_checked(dest.read_bytes(),fid)
                f.write(obu)
                checks.append(hsh)
                refs.append(Path(str(dest)+'.last'))
                r=meta[f'{fid:x}']
                assert r['prior']==(1-key)*15232 and r['written']==r['verified']==15232
                assert r['columns']==(1-key)*1792*240
                r['bytes']=len(obu)
        out=validate(stream,w,h,checks,ff=FF,reference=refs)
        # Width=1 duplicates every pair into two adjacent samples and
        # cannot reproduce the hardware's four packed strip layout.
        from F.verify.check_last import decode
        from next.terra.strips import Columns
        from types import FunctionType
        incompatible=FunctionType(decode.__code__,{**decode.__globals__,'Repack':Columns},'wrong_layout',decode.__defaults__)
        try:incompatible(stream,w,h,checks,'libdav1d',FF,refs)
        except ValueError as e:
            assert 'LAST check mismatch' in str(e),str(e)
            out['columns_rejected']=str(e)
        else:raise ValueError('unexpected width=1 decoder match')
        out.update(core=sha(core),records=meta)
        print(scene,out['pictures'],sum(r['left32']+r['right32'] for r in meta.values()),sum(r['offset4'] for r in meta.values()),max(r['bytes'] for r in meta.values()))
        (HERE/'results'/f'H15-{scene}.json').write_text(json.dumps(out,indent=2)+'\n')
if __name__=='__main__':
    for s in sys.argv[1:] or ('stress','01','02'):inspect(s)
