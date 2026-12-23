"""Short direct-core sims on native training prefixes. Only digests and measurements persist."""
from pathlib import Path
import sys,os,hashlib,json,struct,subprocess,time,tempfile,csv,statistics,argparse
from concurrent.futures import ThreadPoolExecutor
here=Path(__file__).resolve().parent
root=here.parents[1]
sys.path.insert(0,str(root))
from B.encode import packet
from F.bench.key_policy import KeyPolicy
from F.verify.check_last import validate
from duel.sol.policy import Policy
from sweep import source,sha
FF=Path(sys.executable).with_name('ffmpeg')
BASE=[str(FF),'-hide_banner','-nostdin','-xerror','-v','error','-threads','1','-filter_threads','1']
RAW=['-f','rawvideo','-pix_fmt','yuv420p','-video_size','1920x1080','-framerate','30','-i']
W,H=854,480
SIZE=W*H*3//2
def run(case):
    core,trial,code,scene,n,regional=case
    d=here/('region' if regional else 'results')
    d.mkdir(exist_ok=True)
    fname=d/f'{trial}-{scene}-{n}.json'
    if fname.is_file():
        info=json.loads(fname.read_text())
        assert info['core']==sha(core)
        return info
    native=hashlib.sha256();fed=hashlib.sha256()
    opt=Policy(W,H)
    cadence=KeyPolicy(period=90,auto_cut=True)
    rows=[];checks=[]
    ref=source(scene)[0]
    decode=[*BASE,*RAW,ref,'-vf','scale=854:480:flags=lanczos,setsar=1','-frames:v',str(n),'-threads','1','-f','rawvideo','-']
    t=time.monotonic()
    with tempfile.TemporaryDirectory(dir=here) as temp:
        tmp=Path(temp)
        bit=tmp/'temp.obu'
        with subprocess.Popen(decode,stdout=subprocess.PIPE) as src,bit.open('wb') as out,subprocess.Popen([core],stdin=subprocess.PIPE,stdout=subprocess.PIPE) as proc:
            for i in range(n):
                raw=src.stdout.read(SIZE)
                assert len(raw)==SIZE
                native.update(raw)
                key=cadence.select((W,H),raw)
                pic,gain=opt.apply(raw); assert gain==5
                fed.update(pic)
                proc.stdin.write(bytes([key,code]));proc.stdin.write(pic);proc.stdin.flush()
                header=proc.stdout.read(40)
                length,cycles,first,k,rb,wb=struct.unpack_from('<6I',header)
                checks.append(header[24:][::-1].hex())
                assert k==key and wb==487424 and rb==(0 if k else wb)
                tile=proc.stdout.read(length)
                assert len(tile)==length
                payload=packet(tile,W,H,160,key)
                out.write(payload)
                cadence.accept((W,H),key)
                rows.append([i,k,len(payload),cycles,first])
            proc.stdin.close()
            assert not src.stdout.read(1) and src.wait()==0 and proc.wait()==0
        meta=validate(bit,W,H,checks,ff=FF)
        meta.update(scene=scene,trial=trial,n=n,native_sha256=native.hexdigest(),conditioned_sha256=fed.hexdigest(),
                    core=sha(core),code=code,rows=rows)
        prev=root/'duel/sol/runs/final-90'/scene/'encode.json'
        if n==90 and prev.is_file():
            old=json.loads(prev.read_text())
            for field in ['native_sha256','conditioned_sha256']+(['obu_sha256'] if trial in ('base','bypass','rt0') else []):
                assert meta[field]==old[field],field
        filt=r"[0:v]crop=854:480:0:0,scale=1920:1080:flags=bicubic,setsar=1[d];[d][1:v]libvmaf=model='version=vmaf_v0.6.1\:name=vmaf|version=vmaf_v0.6.1neg\:name=neg':n_threads=1:log_fmt=json:log_path=quality.json:shortest=1:repeatlast=0:feature=name=float_ssim"
        cmd=[*BASE,'-r','30','-c:v','libdav1d','-f','obu','-i',bit,'-threads','1',*RAW,ref,
             '-filter_complex_threads','1','-filter_complex',filt,'-frames:v',str(n),'-threads','1','-f','null','-']
        subprocess.run(cmd,cwd=tmp,check=True)
        data=json.loads((tmp/'quality.json').read_text())['frames']
        assert len(data)==n
        for key in ['vmaf','neg','float_ssim']:
            arr=[r['metrics'][key] for r in data];meta[key]=statistics.mean(arr)
            for rec,v in zip(rows,arr,strict=True):rec.append(v)
        if regional:
            from regional import region_score
            region_score(decode,BASE,bit,meta,ref)
    sizes=[r[2] for r in rows]
    windows=[sum(sizes[i:i+30]) for i in range(n-29)]
    meta.update(kbps=.24*sum(sizes)/n,max_bytes=max(sizes),window_peak=max(windows,default=0),oversize=sum(z>3333 for z in sizes),
                excess_windows=sum(z>100000 for z in windows),elapsed=round(time.monotonic()-t,2))
    fname.write_text(json.dumps(meta,indent=1))
    print(scene,trial,*[round(meta[k],5) for k in ('vmaf','neg','float_ssim','kbps','max_bytes','window_peak','elapsed')],flush=True)
    return meta
if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('names',nargs='+')
    parser.add_argument('--scenes',default='01,02')
    parser.add_argument('-j',type=int,default=2)
    parser.add_argument('-n',type=int,default=90)
    parser.add_argument('--binary',default='sweep')
    parser.add_argument('--regional',action='store_true')
    a=parser.parse_args()
    assert 1<=a.n<=90 and 1<=a.j<=4
    cases=[]
    for tag in a.names:
        if tag=='base':core=root/'duel/sol/build/obj/Vcore';code=5
        else:
            from overlay import MODES
            core=here/'build'/a.binary/'Vcore'
            code=MODES.index(tag) if a.binary=='sweep' else int(tag[2:]) if a.binary=='runtime' else int(tag[4:]) if a.binary=='gate' else 5
        for scene in a.scenes.split(','):cases.append((core,tag,code,scene,a.n,a.regional))
    with ThreadPoolExecutor(a.j) as pool:results=list(pool.map(run,cases))
    for trial in a.names:
        rows=[r for r in results if r['trial']==trial]
        print(trial,*(round(statistics.mean(r[k] for r in rows),5) for k in ('vmaf','neg','float_ssim','kbps')),max(r['max_bytes'] for r in rows),max(r['window_peak'] for r in rows))
