"""Alternative actual AV1 quantizers. RTL-only study, isolated from the A board image."""
from pathlib import Path
import csv, sys, subprocess, re, json, shutil, argparse
from stage import here,rtl
from encode import packet, budget_for,struct
# Eight-bit DC, AC QTX steps at selected qindices checked with libaom
# av1/common/quant_common.c dc_qlookup_QTX and ac_qlookup_QTX.
STEPS={160:(223,305),190:(340,530),210:(447,771),224:(559,1007),240:(796,1369)}
def chroma(i,dc):
    e=i if i<256 else i-512
    level=(abs(e)*64+dc//2)//dc * (-1 if e<0 else 1)
    # Two 8-point IDCT DC passes with AV1 round shifts.
    idct=lambda x:(x*2896+2048)>>12
    d=(idct((idct(level*dc)+1)>>1)+8)>>4
    return ((level&1023)<<10)|(d&1023)

def stage_quant(q):
    dc,ac=STEPS[q]
    work=here/f'build/quant/{q}'
    shutil.copytree(rtl,work/'rtl',dirs_exist_ok=True)
    p=work/'rtl/su65_shared_transforms.sv'
    s=p.read_text()
    for a,b in ((111,dc//2),(152,ac//2),(293,65536//dc),(214,65536//ac),(223,dc),(305,ac)):
        s=s.replace(f": 15'd{a};",f": 15'd{b};")
        s=s.replace(f": 18'sd{a};",f": 18'sd{b};")
    p.write_text(s)
    p=work/'rtl/su65_anchor_worker.sv'
    s=p.read_text()
    for i in range(512):
        pattern=rf"(chroma_levels\[{i}\] = \{{20'h)\w+"
        s=re.sub(pattern,lambda m:m[1]+f"{chroma(i,dc):05x}",s)
    p.write_text(s)

def score_quant(q,scenes,frames=2,h=360):
    from tempfile import TemporaryDirectory
    from statistics import mean
    ff=Path(sys.executable).with_name('ffmpeg')
    work=here/f'build/quant/{q}'
    binary=here/'build/obj_dir/Vfpv_a' if q==160 else work/'obj/Vfpv_a'
    w={360:640,480:854,540:960,720:1280,1080:1920}[h]
    if h!=360:work=work/str(h)
    work.mkdir(parents=True,exist_ok=True)
    dest=work/'batch.i420'
    with dest.open('wb') as f:
        for scene in scenes:
            with (here.parent/'work'/f'{scene}-{h}p30-30.i420').open('rb') as src:
                f.write(src.read(w*h*3//2*frames))
    run=work/'batch.tiles'
    subprocess.run([str(binary),str(dest),str(w),str(h),str(budget_for(30)),'160',str(run)],check=True)
    with run.open('rb') as f:
        for scene in scenes:
            pieces=[]
            for idx in range(frames):
                n,t,first=struct.unpack('<III',f.read(12))
                pieces.append(packet(f.read(n),w,h,q))
            path=work/f'{scene}.obu'
            path.write_bytes(b''.join(pieces))
            source=Path.home()/f'Videos/certuspro-suite/unique/raw/{scene}.i420'
            with source.open('rb') as inp:
                ref=inp.read(frames*3110400)
            command=[str(ff),'-nostdin','-v','error','-xerror','-filter_complex_threads','1',
                       '-threads','1','-f','obu','-c:v','libdav1d','-i',str(path),
                       '-threads','1','-f','rawvideo','-s','1920x1080','-pix_fmt','yuv420p','-i','pipe:0',
                       '-filter_complex',f'[0:v]crop={w}:{h}:0:0,scale=1920:1080:flags=bicubic,setsar=1[z];[z][1:v]libvmaf=model=version=vmaf_v0.6.1:n_threads=1:log_fmt=json:log_path={scene}.json:shortest=1:repeatlast=0:feature=name=float_ssim','-f','null','-']
            subprocess.run(command,cwd=work,input=ref,check=True)
            scores=json.loads((work/f'{scene}.json').read_text())['frames']
            assert len(scores)==frames
            yield dict(q=q,scene=scene,frames=frames,kbps=len(path.read_bytes())*0.24/frames,
                       vmaf=mean(r['metrics']['vmaf'] for r in scores),
                       ssim=mean(r['metrics']['float_ssim'] for r in scores))

if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--stage',action='store_true')
    ap.add_argument('--height',type=int,default=360)
    ap.add_argument('--q',type=int,nargs='+',choices=list(STEPS),default=list(STEPS))
    ap.add_argument('--frames',type=int,default=2)
    ap.add_argument('--scenes',nargs='+',default=['01','02','03','04','05','06','08','09','13','16'])
    a=ap.parse_args()
    if a.stage:
        for q in STEPS:
            if q!=160: stage_quant(q)
    else:
        writer=csv.DictWriter(sys.stdout,fieldnames='q scene frames kbps vmaf ssim'.split())
        writer.writeheader()
        for q in a.q:
            for row in score_quant(q,a.scenes,a.frames,a.height):
                writer.writerow(row)
                sys.stdout.flush()
