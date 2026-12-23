"""H ingress, independent AXI bus checks, exact dual-decoder LAST validation."""
from stress import pictures
from measure import HERE,FF,ROOT,KeyPolicy,Conditioner,BASE,RAW,w,h,size,sha
import statistics as st,hashlib,csv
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
def inspect(scene,options,n=30):
    assert options in (11,15) and n==30 and scene in ('01','02')
    if options==11:
        from F.verify.check_last import validate
    else:
        from strips import validate
    ref=Path.home()/'Videos/certuspro-suite/unique/raw'/f'{scene}.i420'
    conditioned=hashlib.sha256()
    destdir=HERE/'results'/f'H{options}-c5-{n:02}'/scene
    destdir.mkdir(parents=True,exist_ok=True)
    if (destdir/'encode.json').exists():return

    core=HERE/f'build/H{options}/obj/Vfast'
    with tempfile.TemporaryDirectory(dir=HERE/'build') as d:
        td=Path(d)
        command=[core]
        outs=[]
        for i,sample in enumerate(native(scene,n)):
            key,gain=sample[:2]
            conditioned.update(sample[2:])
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
                assert r['columns']==(1-key)*1792*16*options
                r['bytes']=len(obu)
                r.update(frame=len(checks)-1,key=key,last_check128=hsh)
        out=validate(stream,w,h,checks,ff=FF,reference=refs)
        rows=list(meta.values())
        prior=HERE/'results'/f'F{options}-c5-{n:02}'/scene/'encode.json'
        pair=json.loads(prior.read_text())
        assert pair['conditioned_sha256']==conditioned.hexdigest()
        assert pair['key_frames']==[r['frame'] for r in rows if r['key']]
        cmd=[*BASE,'-r','30','-c:v','libdav1d','-f','obu','-i',stream,'-threads','1',*RAW,ref,
            '-filter_complex_threads','1','-filter_complex',
            rf"[0:v]crop={w}:{h}:0:0,scale=1920:1080:flags=bicubic,setsar=1[d];[d][1:v]libvmaf=model='version=vmaf_v0.6.1\:name=vmaf|version=vmaf_v0.6.1neg\:name=neg':n_threads=1:log_fmt=json:log_path=vmaf.json:shortest=1:repeatlast=0:feature=name=float_ssim",
            '-frames:v',str(n),'-threads','1','-f','null','-']
        subprocess.run(cmd,cwd=td,check=True)
        metrics=json.loads((td/'vmaf.json').read_text())['frames']
        for i,(r,metric) in enumerate(zip(rows,metrics,strict=True)):
            assert metric['frameNum']==i
            r.update({k:metric['metrics'][k] for k in ['vmaf','neg','float_ssim']})
    stats={k:st.mean(r[k] for r in rows) for k in ('codec_cycles','cycles','vmaf','neg','float_ssim')}
    stats.update(max_bytes=max(r['bytes'] for r in rows),max_window=sum(r['bytes'] for r in rows),kbps=sum(r['bytes'] for r in rows)*.008)
    assert len(rows)==n
    for r in rows:r['rolling_30']=stats['max_window'] if r['frame']==29 else ''
    with (destdir/'frames.csv').open('w') as f:
        writer=csv.DictWriter(f,fieldnames=rows[0]);writer.writeheader();writer.writerows(rows)
    out.update(scene=scene,core=sha(core),mode=options,conditioned_sha256=conditioned.hexdigest(),
               key_frames=pair['key_frames'],cost=5,gain=1,aq=15,stats=stats,csv=sha(destdir/'frames.csv'))
    (destdir/'encode.json').write_text(json.dumps(out,indent=2)+'\n')
    print(scene,options,stats,flush=True)
if __name__=='__main__':
    for opt in (15,11):
        for scene in ('01','02'):inspect(scene,opt)
