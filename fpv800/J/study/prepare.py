from pathlib import Path
from hashlib import sha256
import sys,subprocess,os

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
SUITE=Path.home()/'Videos/certuspro-suite/unique'
FF=Path(sys.executable).with_name('ffmpeg')
BASE=[FF,'-hide_banner','-nostdin','-xerror','-v','error','-threads','1','-filter_threads','1']
W,H=960,540
START,N=405,90
RAW=1920*1080*3//2
NATIVE=W*H*3//2
LAST=587520
BUILD=HERE/'build'
SIM=BUILD/'obj/Vcore'

def sha(path):
    with path.open('rb') as f:
        h=sha256()
        while block:=f.read(1048576):
            h.update(block)
        return h.hexdigest()

def require(ok,reason):
    if not ok: raise ValueError(reason)

def source(scene):
    return SUITE/'raw'/f'{scene}.i420'

def raw_args(w,h):
    return ['-f','rawvideo','-pix_fmt','yuv420p','-video_size',f'{w}x{h}','-framerate','30','-i']

def encode(scene):
    directory=BUILD/'runs'/scene
    directory.mkdir(parents=True,exist_ok=True)
    path=directory/'native.i420'
    if not path.exists():
        with source(scene).open('rb') as src,path.open('wb') as out:
            src.seek(START*RAW)
            subprocess.run([*BASE,*raw_args(1920,1080),'pipe:0','-vf','scale=960:540:flags=lanczos,setsar=1',
                            '-frames:v',str(N),'-threads','1','-f','rawvideo','-'],stdin=src,stdout=out,check=True)
    require(path.stat().st_size==N*NATIVE,'bad source size')
    if not (directory/'encoded').exists():
        with (directory/'run.log').open('w') as log:
            subprocess.run([SIM,path,directory/'tiles.bin',directory/'last.bin'],stderr=log,check=True)
        require((directory/'last.bin').stat().st_size==N*LAST,'bad replacement size')
        (directory/'encoded').write_text(sha(SIM)+'\n')
    require((directory/'encoded').read_text().strip()==sha(SIM),'stale build')
    return directory

if __name__=='__main__':
    for scene in sys.argv[1:]:
        print(encode(scene),flush=True)
