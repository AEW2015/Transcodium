"""Native-region fidelity and a single 11-frame source-tracking sample. Memory only."""
import subprocess,json,math,threading
import numpy as np
from vision.score import tracks
LOCK=threading.Lock()
W,H=854,480
NATIVE=W*H*3//2
SIZE=1920*1080*3//2

def region_score(native_cmd,base,bit,meta,ref):
    n=meta['n']; mid=n//2
    assert mid+11<=n
    dec=[*base,'-c:v','libdav1d','-f','obu','-i',bit,'-vf','crop=854:480:0:0','-fps_mode','passthrough','-threads','1','-pix_fmt','yuv420p','-f','rawvideo','-']
    sq_y=sq_center=sq_uv=0
    with subprocess.Popen(native_cmd,stdout=subprocess.PIPE) as src,subprocess.Popen(dec,stdout=subprocess.PIPE) as rec:
        for i in range(n):
            x=np.frombuffer(src.stdout.read(NATIVE),np.uint8)
            y=np.frombuffer(rec.stdout.read(NATIVE),np.uint8)
            assert x.size==y.size==NATIVE
            err_sq=np.square(np.subtract(x,y,dtype=np.int16),dtype=np.int32)
            luma=err_sq[:W*H].reshape(H,W)
            sq_y+=int(luma.sum())
            sq_center+=int(luma[128:384,128:768].sum())
            sq_uv+=int(err_sq[W*H:].sum())
        assert not src.stdout.read(1) and not rec.stdout.read(1) and rec.wait()==src.wait()==0
    area=640*256
    def psnr(error,samples):return 10*math.log10(255**2*samples/error)
    rec=[*base,'-c:v','libdav1d','-f','obu','-i',bit,'-vf',
         f'trim=start_frame={mid}:end_frame={mid+11},crop=854:480:0:0,scale=1920:1080:flags=bicubic,setsar=1',
         '-fps_mode','passthrough','-threads','1','-frames:v','11','-pix_fmt','yuv420p','-f','rawvideo','-']
    pred=np.frombuffer(subprocess.check_output(rec),np.uint8).reshape(11,1620,1920)[:,:1080]
    raw=np.memmap(ref,mode='r',dtype='u1',offset=mid*SIZE,shape=(11,1620,1920))[:,:1080]
    with LOCK:task=tracks(raw,pred)
    meta.update(p_center=psnr(sq_center,n*area),p_border=psnr(sq_y-sq_center,n*(W*H-area)),
                p_y=psnr(sq_y,n*W*H),p_uv=psnr(sq_uv,n*W*H//2),tick=mid,**task)
