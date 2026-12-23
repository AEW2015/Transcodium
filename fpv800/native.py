"""Upsampling-only control and selected-picture native VMAF on the 30 Hz inputs."""
from score import *
def one(idx,h):
    w=GEOM[h]
    raw=path(idx,h,30,30)
    full=path(idx,1080,30,30)
    n=30
    files=[('resample',raw,full,f'scale=1920:1080:flags=bicubic')]+[(a,E/f'sim/{a}-{h}p30'/idx/'stream.obu',raw,f'crop={w}:{h}:0:0') for a in 'AB']
    results={}
    for tag,p,ref,vf in files:
        if not p.exists() or (tag!='resample' and not p.with_name('encode.json').exists()):continue
        def args(r):return ['-f','rawvideo','-pix_fmt','yuv420p','-video_size',r,'-framerate','30','-i']
        a=args(f'{w}x{h}') if tag=='resample' else ['-c:v','libdav1d','-f','obu','-i']
        if tag=='resample' and h==1080:continue
        with TemporaryDirectory(dir=NATIVE) as tmp:
            subprocess.run([*BASE,*a,p,'-threads','1',*args('1920x1080' if tag=='resample' else f'{w}x{h}'),ref,
              '-filter_complex_threads','1','-filter_complex',
              f'[0:v]{vf},setsar=1,settb=1/30,setpts=N[x];[1:v]setsar=1,settb=1/30,setpts=N[y];[x][y]libvmaf=model=version=vmaf_v0.6.1:n_threads=1:log_fmt=json:log_path=m.json:shortest=1:repeatlast=0:feature=name=float_ssim',
              '-fps_mode','passthrough','-enc_time_base','1:30','-threads','1','-f','null','-'],check=True,cwd=tmp)
            rows=json.loads((Path(tmp)/'m.json').read_text())['frames']
            assert len(rows)==n
            results[tag]={key:[x['metrics'][key] for x in rows] for key in ('vmaf','float_ssim')}
    (E/'native').mkdir(exist_ok=True)
    (E/'native'/f'{idx}-{h}.json').write_text(json.dumps(results))
    return (idx,h,[(k,round(mean(v['vmaf']),2)) for k,v in results.items()])
if __name__=='__main__':
    run([(i,h) for i in SCENES for h in (360,480,540,720)],one,2)
