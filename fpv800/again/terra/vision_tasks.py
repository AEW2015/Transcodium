"""Score sampled display windows using the established YOLOX, OCR and optical flow setup."""
from pathlib import Path
import sys,os
import subprocess,hashlib
import numpy as np
from metric import BASE,RAW,DIMS
ROOT=Path(__file__).resolve().parents[2]
SIZE=3110400
def start_ticks(meta):
    n=meta['timeline']
    assert n>=23
    if meta['live'] or n<600:return [n//2]
    return [((2*i+1)*(n//30)//20)*30+3*i for i in range(10)]
def scan(src,meta,streams,out):
    os.environ['OMP_THREAD_LIMIT']='1'
    sys.path.insert(0,str(ROOT))
    from vision.score import score,summarize
    windows={k:[]for k in streams}
    args=[*BASE,*RAW,DIMS,'-framerate','30','-i','pipe:0','-vf','scale=1920:1080:flags=bicubic,setsar=1',
          '-fps_mode','passthrough','-threads','1','-pix_fmt','yuv420p','-f','rawvideo','-']
    for tick in start_ticks(meta):
        with src.open('rb') as file:
            file.seek(SIZE*tick)
            original=file.read(SIZE*11)
            assert len(original)==SIZE*11
        for key,seq in streams.items():
            sample=b''.join(seq[j]for j in range(tick,tick+11))
            up=subprocess.check_output(args,input=sample)
            assert len(up)==SIZE*11
            stats=score(original,up,frames=[0],ref_start=0,steps=10,psm=6 if meta['scene']=='16'else 11)
            windows[key].append(dict(tick=tick,phase=tick%30,source_sha256=hashlib.sha256(original).hexdigest(),**stats))
    out['windows']=windows
    for key,rows in windows.items():
        out['full'][key]['tasks']=summarize(rows)
        if 'holdout'in out:out['holdout'][key]['tasks']=summarize([q for q in rows if q['tick']>=540])
