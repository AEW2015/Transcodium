"""Reproduce the deployed tracking-only branch without storing pictures."""
from pathlib import Path
import subprocess
from again.terra.receiver import Filter
from improve.terra.settings import TRACK
from vision.score import score, SIZE
def windows(stream,source,n,ff):
    w,h=854,480
    b=w*h*3//2
    up=[*ff,'-f','rawvideo','-pix_fmt','yuv420p','-video_size','854x480','-framerate','30','-i','pipe:0','-vf','scale=1920:1080:flags=bicubic,setsar=1','-threads','1','-pix_fmt','yuv420p','-f','rawvideo','-']
    data=subprocess.check_output([*ff,'-c:v','libdav1d','-f','obu','-i',stream,'-vf','crop=854:480:0:0','-threads','1','-pix_fmt','yuv420p','-f','rawvideo','-'])
    assert len(data)==n*b
    f=Filter(params=TRACK)
    samples=[]
    with source.open('rb') as src:
        for start in range(1,n-10,12):
            src.seek(start*SIZE)
            original=src.read(11*SIZE)
            filtered=b''.join(bytes(f.apply(data[i*b:(i+1)*b]))for i in range(start,start+11))
            image=subprocess.check_output(up,input=filtered)
            assert len(image)==len(original)==SIZE*11
            q=score(original,image,frames=[0],ref_start=0,steps=10,objects=False,ocr=False)
            samples.append(dict(start=start,**{k:q[k] for k in ('track_ref','track_match','track_found')}))
    return samples
