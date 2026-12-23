"""Exercise physical-profile requester, external reference feedback and reconstruction."""
import lpc7b,os,subprocess
from pathlib import Path
from hashlib import sha256

here=Path(__file__).resolve().parent
os.chdir(here)
ff=Path(os.environ.get('FFMPEG',str(Path.home()/'amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/ffmpeg')))
p=here/'build/dma'
for w,h in lpc7b.SHAPES:
    cw,ch=((w+63)//64)*64,((h+63)//64)*64
    test=p/f'test{h}'
    subprocess.run([ff,'-v','error','-y','-threads','1','-filter_threads','1','-f','rawvideo','-pix_fmt','yuv420p','-s','1920x1080','-r','30','-i',Path.home()/'Videos/certuspro-suite/unique/raw/01.i420','-vf',f'scale={w}:{h}:flags=lanczos','-frames:v','3','-threads','1','-f','rawvideo',str(test)+'.i420'],check=True)
    ref=None
    raw=open(str(test)+'.i420','rb')
    stream,decoded=bytearray(),bytearray()
    fid=lpc7b.frame_id(0xffff0000,w,h,30)
    for i in range(3):
        part=str(test)+f'-{i}'
        data=lpc7b.pack(raw.read(w*h*3//2),w,h,ref)
        Path(part+'.in').write_bytes(data)
        subprocess.run([p/'Vdma_bench_wide',part+'.in',part+'.out'],check=True,env={**os.environ,'FPV_B_HI':str(fid>>32)})
        envelope=Path(part+'.out').read_bytes()
        packet,ref=lpc7b.parse(envelope,fid)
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
