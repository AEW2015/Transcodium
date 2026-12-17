"""Score the exact decoded sequences with VMAF v1 in addition to v0.6.1."""
import csv,json,sys,subprocess
from tempfile import TemporaryDirectory
from pathlib import Path
from hashlib import sha256

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from verify import RAW_BYTES
from av2_benchmark import decoder, crop, file_hash

def run(build,inputs,path):
    scene=path.parent.name
    info=json.loads((path/'info.json').read_text())
    ivf=path/'AV02.ivf'
    if file_hash(ivf)!=info['ivf_sha256'] or file_hash(decoder())!=info['decoder_sha256']:
        raise ValueError('IVF or decoder changed')
    raw=(build/'inputs' if scene=='freestyle-peak' else inputs)/scene/'reference.i420'
    with TemporaryDirectory(dir=path) as tmp:
        tmp=Path(tmp)
        with raw.open('rb') as source, (tmp/'visible').open('wb') as ref:
            for _ in range(info['frames']):
                ref.write(crop(source.read(RAW_BYTES)))
        subprocess.run([decoder(),'--i420','--output-bit-depth=8','-o',tmp/'decoded',ivf],check=True)
        if file_hash(tmp/'visible')!=info['visible_sha256'] or file_hash(tmp/'decoded')!=info['decoded_visible_sha256']:
            raise ValueError('Visible pixel mismatch')
        args=['-f','rawvideo','-pix_fmt','yuv420p','-framerate','30','-video_size','1920x1080','-i']
        filt=('[0:v]format=yuv420p10le[d];[1:v]format=yuv420p10le[r];'
              '[d][r]libvmaf=model=version=vmaf_v1.0.16_3d0h:n_threads=2:log_fmt=json:log_path=v1.json')
        subprocess.run(['ffmpeg','-nostdin','-v','error','-xerror',*args,'decoded',*args,'visible',
                         '-filter_complex_threads','2','-lavfi',filt,'-f','null','-'],check=True,cwd=tmp)
        scored=json.loads((tmp/'v1.json').read_text())['frames']
        if [r['frameNum'] for r in scored]!=list(range(info['frames'])):
            raise ValueError('Wrong score count')
        (tmp/'v1.json').replace(path/'v1.json')
        # Full-resolution, unmodified decoded frame. Scale only for browser display.
        for key in (['decoded','visible'] if path.name=='pilot' else ['decoded']):
            output=path/('sample.png' if key=='decoded' else 'source.png')
            subprocess.run(['ffmpeg','-nostdin','-v','error','-colorspace','bt709','-color_range','tv',
                            *args,tmp/key,'-vf','select=eq(n\\,3)','-frames:v','1','-threads','1',
                            tmp/'pic.png'],check=True)
            (tmp/'pic.png').replace(output)
        print('V1',scene,path.name,flush=True)

if __name__=='__main__':
    build,inputs,output=map(lambda x:Path(x).resolve(),sys.argv[1:])
    for item in sorted(output.glob('*/*/frames.csv')):
        if not (item.parent/'sample.png').exists():
            run(build,inputs,item.parent)
