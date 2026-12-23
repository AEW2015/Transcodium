"""Score the paired C and D hardware runs. Process camera arrays in host memory offline."""
from pathlib import Path
import subprocess,sys,os,json,hashlib,tempfile,multiprocessing as mp
from concurrent.futures import ProcessPoolExecutor,as_completed
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from C.bench.evaluate import BASE,SIZE,np,E,long_run,recompute,jread
import score

def decode_ram(tmp,d,w,h,n):
    frames=np.empty((n,SIZE),np.uint8)
    scratch=bytearray(SIZE)
    digests=[]
    for lib in ('libdav1d','libaom-av1'):
        args=[*BASE,'-c:v',lib,'-f','obu','-i',d/'stream.obu','-vf',f'crop={w}:{h}:0:0,scale=1920:1080:flags=bicubic,setsar=1',
            '-fps_mode','passthrough','-threads','1','-pix_fmt','yuv420p','-f','rawvideo','-']
        sha=hashlib.sha256()
        with subprocess.Popen(args,stdout=subprocess.PIPE) as proc:
            for j,frame in enumerate(frames):
                received=frame if lib=='libdav1d' else scratch
                assert proc.stdout.readinto(received)==SIZE
                if lib!='libdav1d':assert memoryview(frame)==scratch,(d,j)
                sha.update(received)
            assert not proc.stdout.read(1) and proc.wait()==0
        digests.append(sha.hexdigest())
    assert digests[0]==digests[1]
    return frames,digests

def measure_stream(tmp,src,dec,pics,ix):
    args=['-f','rawvideo','-pix_fmt','yuv420p','-video_size','1920x1080','-framerate','30','-i']
    cmd=[*BASE,*args,'pipe:0','-threads','1',*args,src,'-filter_complex_threads','1','-filter_complex',
        '[0:v][1:v]libvmaf=model=version=vmaf_v0.6.1:n_threads=1:log_fmt=json:log_path=m.json:shortest=1:repeatlast=0:feature=name=float_ssim',
        '-threads','1','-f','null','-']
    with subprocess.Popen(cmd,stdin=subprocess.PIPE,cwd=tmp) as proc:
        blank=bytes([16])*2073600+bytes([128])*1036800
        for j in ix:proc.stdin.write(pics[j] if j>=0 else blank)
        proc.stdin.close()
        assert proc.wait()==0
    data=jread(tmp/'m.json')['frames']
    assert [x['frameNum'] for x in data]==list(range(len(ix)))
    return [[x['metrics'][k] if j>=0 else 0. for j,x in zip(ix,data)] for k in ('vmaf','float_ssim')]

def job(d):
    if (d/'score.json').exists():return str(d)+' cached'
    m=jread(d/'encode.json')
    if m['live']:
        recompute(d)
        return long_run(d,decode_ram,measure_stream)
    # Use bounded scratch for the 30- and 90-frame comparison clips.
    with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
        save=score.ROOT
        score.ROOT=Path(tmp)
        try:
            (score.ROOT/'work').mkdir()
            return score.score_dir(d)
        finally:score.ROOT=save

def run(arch):
    group={'C':'confirmC-fast','D':'boardD'}[arch]
    dirs=[p.parent for g in [group,group+'-extended'] for p in sorted((E/g).glob('*/*/encode.json'))]
    cams=[next((E/(group+f'-live{i}')).glob('*/*/encode.json')).parent for i in range(1,4)]
    assert len(dirs)==66 and len(cams)==3
    with ProcessPoolExecutor(int(os.environ.get('WORKERS','6')),mp_context=mp.get_context('spawn')) as pool:
        for r in as_completed([pool.submit(job,d) for d in cams+dirs]):print(r.result(),flush=True)

def selftest():
    d=E/'boardC-live4/C-480p30/cam'
    with tempfile.TemporaryDirectory(dir='/tmp') as folder:
        t=Path(folder)
        for name in ['stream.csv','stream.obu','encode.json']:(t/name).symlink_to(d/name)
        print(long_run(t,decode_ram,measure_stream))
        for f in ('score.json','scores.json'):
            a,b=jread(t/f),jread(d/f)
            if a!=b:print(f,[(k,str(a.get(k))[:115],str(b.get(k))[:115]) for k in a.keys()|b.keys() if a.get(k)!=b.get(k)][:10])
            assert a==b,f
    print('PASS streamed and disk-based frame-by-frame metrics')
if __name__=='__main__':
    if sys.argv[1]=='--selftest':selftest()
    else:run(sys.argv[1])
