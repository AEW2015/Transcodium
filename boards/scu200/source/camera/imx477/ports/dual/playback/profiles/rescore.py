"""Re-decode the simulated town excerpt. Compare the same 30 frames with VMAF v1."""
from pathlib import Path
from tempfile import TemporaryDirectory
from statistics import fmean
from hashlib import sha256
import argparse, json, sys, subprocess
CAM = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(CAM/'host'),str(CAM/'verify')]
from av2_benchmark import crop
from csv import DictWriter
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('build',type=Path)
parser.add_argument('inputs',type=Path)
parser.add_argument('decoder',type=Path,help="AVM v1.0.0 avmdec")
args=parser.parse_args()
def read(p):
    return json.loads(p.read_text())
def run(*cmd):
    subprocess.run(cmd,check=True,stdout=subprocess.DEVNULL)
data=[]
with TemporaryDirectory() as stage:
    p=Path(stage)
    ref=p/'raw.yuv'
    with (args.inputs/'town/reference.i420').open('rb') as raw, ref.open('wb') as r:
        for _ in range(30):
            r.write(crop(raw.read(3133440)))
    assert ref.stat().st_size==3110400*30
    paths=[(mode,args.build/('town-'+mode)/'candidate/town') for mode in ['P','E','PPPPPEEEEE'*3]]
    for run_name,folder in paths:
        for codec in ('AV01','AV02'):
            ivf=folder/(codec+'.ivf')
            result=read(folder/'results.json')[codec]
            assert result['ivf_sha256']==sha256(ivf.read_bytes()).hexdigest()
            assert result['visible_sha256']==sha256(ref.read_bytes()).hexdigest()
            dec=p/'dec.yuv'
            if codec=='AV02':
                run(args.decoder,'--i420','--output-bit-depth=8','-o',dec,ivf)
            else:
                run('ffmpeg','-nostdin','-loglevel','error','-xerror','-threads','2','-c:v','libdav1d','-i',ivf,'-vf','crop=1920:1080:0:0','-threads','1','-f','rawvideo','-pix_fmt','yuv420p',dec)
            assert dec.stat().st_size==ref.stat().st_size
            assert result['decoded_visible_sha256']==sha256(dec.read_bytes()).hexdigest()
            rawargs=['-f','rawvideo','-pix_fmt','yuv420p','-framerate','30','-video_size','1920x1080','-i']
            output=p/'score.json'
            filt=f'[0:v]format=yuv420p10le[dist];[1:v]format=yuv420p10le[ref];[dist][ref]libvmaf=model=version=vmaf_v1.0.16_3d0h:n_threads=3:log_fmt=json:log_path={output}'
            run('ffmpeg','-nostdin','-loglevel','error','-xerror',*rawargs,dec,*rawargs,ref,'-filter_complex_threads','2','-lavfi',filt,'-f','null','-')
            frames=read(output)['frames']
            assert len(frames)==30
            row=dict(profile=run_name,codec=codec,keys=len(result['key_indices']),mbps=round(result['native_bytes']*8e-6,6),v0=round(result['mean_vmaf'],6),v1=round(fmean(a['metrics']['vmaf'] for a in frames),6))
            print(row,flush=True)
            data.append(row)
            dec.unlink()
with (args.build/'town-vmaf.csv').open('w',newline='') as f:
    w=DictWriter(f,fieldnames=data[0].keys(),lineterminator='\n')
    w.writeheader()
    w.writerows(data)
