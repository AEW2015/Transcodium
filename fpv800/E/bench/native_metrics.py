"""Within-resolution compression only. Compare all 30 displayed samples at the original input geometry."""
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
import subprocess,json,sys,os
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from score import BASE,sha,E,path,GEOM
from totals import jread
out=ROOT/'E/results/native'
out.mkdir(exist_ok=True)
def one(folder):
    m=jread(folder/'encode.json')
    i,h,w=m['scene'],m['height'],m['width']
    assert m['timeline']==30 and m['source_frames']==list(range(30))
    ref=path(i,h,30,30)
    assert sha(ref)==m['native_sha256']
    src=folder/'stream.obu'
    assert sha(src)==m['obu_sha256']
    target=out/(m['obu_sha256']+'-'+m['native_sha256']+'.json')
    if target.exists():return
    filt=(f'[0:v]crop={w}:{h}:0:0,setsar=1,settb=1/30,setpts=N[x];[1:v]setsar=1,settb=1/30,setpts=N[y];'
          '[x][y]libvmaf=model=version=vmaf_v0.6.1:n_threads=1:log_fmt=json:log_path=m.json:shortest=1:repeatlast=0:feature=name=float_ssim')
    with TemporaryDirectory(dir=out) as tmp:
        subprocess.run([*BASE,'-c:v','libdav1d','-f','obu','-i',src,'-threads','1','-f','rawvideo','-pix_fmt','yuv420p',
                        '-video_size',f'{w}x{h}','-framerate','30','-i',ref,'-filter_complex_threads','1','-filter_complex',filt,
                        '-fps_mode','passthrough','-enc_time_base','1:30','-threads','1','-f','null','-'],check=True,cwd=tmp)
        rows=jread(Path(tmp)/'m.json')['frames']
        assert len(rows)==30
        r={key:[x['metrics'][key] for x in rows] for key in ('vmaf','float_ssim')}
        temp=Path(tmp)/'native.json'
        temp.write_text(json.dumps(r)+'\n')
        temp.replace(target)
if __name__=='__main__':
    for group in sys.argv[1:]:
        for case in sorted((E/group).glob('*/*/encode.json')):one(case.parent)
        print(group,'done',flush=True)
