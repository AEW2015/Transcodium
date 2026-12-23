"""Stream cropped native I420 through the same 1080p bicubic VMAF display path."""
from pathlib import Path
import sys,subprocess,json,os,time,statistics
import numpy as np
FF=Path(sys.executable).with_name('ffmpeg')
BASE=[FF,'-hide_banner','-nostdin','-xerror','-v','error','-threads','1','-filter_threads','1']
RAW=['-f','rawvideo','-pix_fmt','yuv420p','-video_size']
W,H=854,480
SIZE=W*H*3//2
DIMS='854x480'
BLANK=b'\x10'*(W*H)+b'\x80'*(W*H//2)
FIELDS='vmaf neg float_ssim psnr_y psnr_cb psnr_cr'.split()
def decoder(stream):
    return subprocess.Popen([*BASE,'-c:v','libdav1d','-f','obu','-i',stream,'-vf','crop=854:480:0:0','-fps_mode','passthrough','-threads','1','-pix_fmt','yuv420p','-f','rawvideo','-'],stdout=subprocess.PIPE)
class Metric:
    def __init__(self,src):
        self.fd=os.memfd_create('receiver-vmaf')
        ff=[*BASE,*RAW,DIMS,'-framerate','30','-i','pipe:0','-threads','1',*RAW,'1920x1080','-framerate','30','-i',src,
            '-filter_complex_threads','1','-filter_complex',
            '[0:v]scale=1920:1080:flags=bicubic,setsar=1[v];'
            '[v][1:v]libvmaf=model=version=vmaf_v0.6.1\\\\:name=vmaf|version=vmaf_v0.6.1neg\\\\:name=neg:n_threads=1:log_fmt=json:'
            f'log_path=/proc/self/fd/{self.fd}:shortest=1:repeatlast=0:feature=name=float_ssim|name=psnr',
            '-threads','1','-f','null','-']
        self.proc=subprocess.Popen(ff,stdin=subprocess.PIPE,pass_fds=(self.fd,))
    def write(self,frame):
        assert self.proc.stdin.write(frame)==SIZE
    def finish(self,n):
        self.proc.stdin.close()
        assert self.proc.wait()==0
        os.lseek(self.fd,0,0)
        with os.fdopen(self.fd,'rb') as log:rows=json.load(log)['frames']
        assert len(rows)==n,(n,len(rows))
        return np.array([[row['metrics'][k] for k in FIELDS]for row in rows],dtype=float)
