"""Exercise physical-profile requester, external reference feedback and reconstruction."""
import lpc7u as lpc7b,os,subprocess
from pathlib import Path
from hashlib import sha256

here=Path(__file__).resolve().parent
os.chdir(here)
ff=Path(os.environ.get('FFMPEG',str(Path.home()/'amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/ffmpeg')))
p=here/'build/dma2'
for w,h in reversed(lpc7b.SHAPES):
    if os.getenv('ONLY') and h not in map(int,os.getenv('ONLY').split(',')): continue
    cw,ch=((w+63)//64)*64,((h+63)//64)*64
    test=p/f'test{h}'
    subprocess.run([ff,'-v','error','-y','-threads','1','-filter_threads','1','-f','rawvideo','-pix_fmt','yuv420p','-s','1920x1080','-r','30','-i',Path.home()/'Videos/certuspro-suite/unique/raw/01.i420','-vf',f'scale={w}:{h}:flags=lanczos','-frames:v','3','-threads','1','-f','rawvideo',str(test)+'.i420'],check=True)
    ref=None
    raw=open(str(test)+'.i420','rb')
    stream,decoded=bytearray(),bytearray()
    fid=lpc7b.frame_id(0xffff0000,w,h,30)
    for i in range(3):
        part=str(test)+f'-{i}'
        buffers=lpc7b.transactions(raw.read(w*h*3//2),w,h,ref)
        cmd=[p/'Vdma_bench_wide']
        results=[]
        for j,data in enumerate(buffers):
            pin=Path(f'{part}-{j}.in')
            pout=Path(f'{part}-{j}.out')
            pin.write_bytes(data)
            cmd.extend([pin,pout])
            results.append(pout)
        subprocess.run(cmd,check=True,env={**os.environ,'FPV_B_HI':str(fid>>32)})
        packet,ref=lpc7b.combine([x.read_bytes() for x in results],fid)
        stream+=packet
        print(w,h,i,len(packet),len(ref),sha256(packet).hexdigest(),flush=True)
        block=0
        rec=bytearray(cw*ch*3//2)
        for sy in range(0,ch,64):
            for sx in range(0,cw,64):
                for b in range(16):
                    x=sx+(b&1)*16+(b&4)*8
                    y=sy+(b&2)*8+(b&8)*4
                    for j in range(16):
                        start=(y+j)*cw+x
                        rec[start:start+16]=ref[block+j:block+256:16]
                    for plane in (0,1):
                        for j in range(8):
                            start=cw*ch+plane*cw*ch//4+(y//2+j)*(cw//2)+x//2
                            rec[start:start+8]=bytes([ref[block+256+plane]])*8
                    assert ref[block+258:block+272]==bytes(14)
                    block+=272
        decoded+=rec
    Path(str(test)+'.obu').write_bytes(stream)
    for codec in ('libdav1d','libaom-av1'):
        check=subprocess.check_output([ff,'-v','error','-xerror','-threads','1','-c:v',codec,'-f','obu','-i','-','-filter_threads','1','-vf',f'crop={cw}:{ch}:0:0,settb=1/30,setpts=N','-fps_mode','passthrough','-enc_time_base','filter','-pix_fmt','yuv420p','-threads','1','-f','rawvideo','-'],input=stream)
        assert decoded==check,codec
        print('PASS exact decoded reference',codec,w,h,len(decoded),sha256(decoded).hexdigest(),flush=True)
