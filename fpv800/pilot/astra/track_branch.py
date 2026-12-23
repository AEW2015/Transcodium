"""Tracking-only input. Compute LK on matched independent display ticks."""
import hashlib,subprocess
from metric import BASE,RAW,DIMS
from vision_tasks import start_ticks,SIZE
from vision.score import score,summarize,i420,H
from pilot.astra.motion import paired

def scan(src,meta,sequence,out):
    windows=[];motion=[];costs=[]
    args=[*BASE,*RAW,DIMS,'-framerate','30','-i','pipe:0','-vf','scale=1920:1080:flags=bicubic,setsar=1',
          '-fps_mode','passthrough','-threads','1','-pix_fmt','yuv420p','-f','rawvideo','-']
    with src.open('rb')as file:
        for tick in start_ticks(meta):
            file.seek(SIZE*tick)
            original=file.read(SIZE*11)
            assert len(original)==SIZE*11
            sample=b''.join(sequence[j]for j in range(tick,tick+11))
            up=subprocess.check_output(args,input=sample)
            assert len(up)==SIZE*11
            unassisted,assisted,budget,elapsed=paired(i420(original)[:,:H],i420(up)[:,:H])
            stats=score(original,up,frames=[0],ref_start=0,steps=10,objects=False,ocr=False)
            windows.append(dict(tick=tick,phase=tick%30,source_sha256=hashlib.sha256(original).hexdigest(),**stats))
            assert all(stats[k]==v for k,v in unassisted.items())
            assert assisted['track_ref']==stats['track_ref'] and assisted['track_found']==stats['track_found']
            motion.append(dict(tick=tick,phase=tick%30,source_sha256=windows[-1]['source_sha256'],**summarize([assisted])))
            costs.append(dict(tick=tick,plain=budget,motion=elapsed))
    assert all(a['source_sha256']==b['source_sha256'] and a['tick']==b['tick'] and a['track_ref']==b['track_ref']
               for a,b in zip(windows,out['windows']['copy'],strict=True))
    out['windows']['track']=windows
    out['windows']['motion']=motion
    out['motion_elapsed_ns']=costs
    for part in ('full','holdout'):
        if part not in out:continue
        q=out[part]
        q['track']['tasks']=summarize([v for v in windows if part=='full' or v['tick']>=540])
        q['motion_tasks']=summarize([v for v in motion if part=='full' or v['tick']>=540])
        q['split_tasks']={key:(q['track']['tasks'][key] if key.startswith('track') else value)
                           for key,value in q['filter']['tasks'].items()}
