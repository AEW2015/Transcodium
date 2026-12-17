"""Estimate inverse chroma mapping on a compatible display. No packet changes."""
import csv,json,sys,subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[5]/'host'))
from av2_benchmark import decoder, crop, file_hash, RAW_BYTES
from summary import SCENES

def run(build,inputs,folder):
    dec=decoder()
    for scene in SCENES:
        path=folder/'runs'/scene/'half'
        info=json.loads((path/'info.json').read_text())
        raw=(build/'inputs' if scene=='freestyle-peak' else inputs)/scene/'reference.i420'
        with TemporaryDirectory(dir=folder) as td:
            tmp=Path(td)
            ivf=path/'AV02.ivf'
            if info['ivf_sha256']!=file_hash(ivf) or info['decoder_sha256']!=file_hash(dec):
                raise ValueError('Stream or decoder mismatch')
            subprocess.run([dec,'--i420','--output-bit-depth=8','-o',tmp/'decoded',ivf],check=True)
            with raw.open('rb') as src,(tmp/'visible').open('wb') as reference:
                for _ in range(info['frames']):
                    reference.write(crop(src.read(RAW_BYTES)))
            if file_hash(tmp/'decoded')!=info['decoded_visible_sha256'] or file_hash(tmp/'visible')!=info['visible_sha256']:
                raise ValueError('Pixel mismatch')
            args=['-f','rawvideo','-pix_fmt','yuv420p','-framerate','30','-video_size','1920x1080','-i']
            gain="lutyuv=y=val:u='clip(2*val-128,0,255)':v='clip(2*val-128,0,255)'"
            subprocess.run(['ffmpeg','-nostdin','-v','error','-xerror',*args,'decoded',
                '-filter_threads','1','-vf',gain,'-f','rawvideo','restored'],cwd=tmp,check=True)
            model='[0:v]format=yuv420p10le[d];[1:v]format=yuv420p10le[r];[d][r]libvmaf=model=version=vmaf_v1.0.16_3d0h:n_threads=3:log_fmt=json:log_path=display.json'
            subprocess.run(['ffmpeg','-nostdin','-v','error','-xerror',*args,'restored',*args,'visible',
                '-filter_complex_threads','2','-lavfi',model,'-f','null','-'],check=True,cwd=tmp)
            v1=json.loads((tmp/'display.json').read_text())['frames']
            values=[]
            y=1920*1080
            for file in ['visible','decoded','restored']:
                values.append(np.fromfile(tmp/file,dtype=np.uint8).reshape(info['frames'],y*3//2))
            r,d,g=values
            if not np.array_equal(d[:,:y],g[:,:y]) or not np.array_equal(g[:,y:],np.clip(d[:,y:].astype(np.int16)*2-128,0,255)):
                raise ValueError(('Invalid inverse',np.sum(d[:,:y]!=g[:,:y]),np.sum(g[:,y:]!=np.clip(d[:,y:].astype(np.int16)*2-128,0,255))))
            with (path/'frames.csv').open() as f:
                rows=list(csv.DictReader(f))
            for row,x,z,score in zip(rows,r,g,v1,strict=True):
                a=x[y:].reshape(2,-1).astype(np.int32)
                b=z[y:].reshape(2,-1).astype(np.int32)
                err=((a-b)**2).sum(axis=0)
                strong=np.max(abs(a-128),axis=0)>24
                row.update(uv_sse=int(err.sum()),strong_uv_sse=int(err[strong].sum()),mode='restored',
                           vmaf_v1=score['metrics']['vmaf'])
            with (path/'display.csv').open('w',newline='') as f:
                w=csv.DictWriter(f,list(rows[0]),lineterminator='\n')
                w.writeheader()
                w.writerows(rows)
            (tmp/'display.json').replace(path/'display.json')
            subprocess.run(['ffmpeg','-nostdin','-v','error','-colorspace','bt709','-color_range','tv',
                *args,tmp/'restored','-vf','select=eq(n\\,3)','-frames:v','1','-threads','1',tmp/'preview.png'],check=True)
            (tmp/'preview.png').replace(path/'display.png')
            print(scene,'verified',flush=True)
if __name__=='__main__':
    run(*[Path(a).resolve() for a in sys.argv[1:]])
