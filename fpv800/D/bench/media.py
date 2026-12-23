"""Compare measured inter coding and simulated receiver loss of exactly one frame."""
from pathlib import Path
import sys,tempfile
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from C.bench.videos import *
from D.bench.key_measure import damaged

def loss():
    with mp4('key-recovery','1442x960',3*30*5) as output:
        for scene in ('01','03','12'):
            groups=['boardD','boardD-key15','boardD-repair']
            folders=[E/g/'D-480p30'/scene for g in groups]
            with tempfile.TemporaryDirectory(dir='/tmp') as temp:
                original=[get(d) for d in folders]
                bad=[np.frombuffer(damaged(d,temp),np.uint8).reshape(-1,SIZE) for d in folders]
            assert len(set(m['native_sha256'] for m,p in original))==1
            canvas=np.full((960,1442,3),BG,np.uint8)
            for j in range(30):
                canvas[:]=BG
                for k,(title,c) in enumerate(zip(['Intact   /   Every 30','Loss   /   Every 30','Loss   /   Every 15','Loss   /   Request at 11'],(WHITE,PINK,BLUE,TEAL))):
                    x=722*(k%2);y=460*(k//2)
                    idx=max(0,k-1);m,p=original[idx]
                    frame=bad[idx][j] if k else p[j]
                    txt(canvas,title,x+14,y+33,.78,c)
                    if k==0:state='KEY' if j in m['keys'] else 'INTER'
                    elif j==9:state='HOLD'
                    elif j in m['keys']:state='KEY'
                    elif np.array_equal(p[j],frame):state='MATCH'
                    else:state='DRIFT'
                    txt(canvas,state,x+562,y+33,.75,TEAL if state in ('MATCH','KEY') else GOLD)
                    canvas[y+47:y+451,x:x+720]=img(frame,(720,404))
                txt(canvas,f'{SCENES[scene]}   /   Frame {j:02d}   /   0.2x',14,948,.70,WHITE)
                txt(canvas,'D hardware AV1   /   Simulated loss at 09   /   Match vs each intact decode',554,948,.68,NOTE)
                if scene=='03' and j==13:jpg('recovery',canvas)
                for _ in range(5):output.write(canvas)

def transport():
    with mp4('transport','1920x496',len(SCENES)*30) as output:
        for i,name in SCENES.items():
            folders=[E/g/f'{a}-480p30'/i for g,a in [('board','B'),('confirmC-fast','C'),('boardD','D')]]
            metas,streams=zip(*(get(p) for p in folders))
            assert len({x['native_sha256'] for x in metas})==1
            canvas=np.full((496,1920,3),BG,np.uint8)
            for k,(title,c) in enumerate(zip(['B   /   Host LAST','C   /   Local LAST','D   /   Local + overlap'],(GOLD,BLUE,TEAL))):
                txt(canvas,title,640*k+20,43,.88,c)
                txt(canvas,f"{metas[k]['kbps']:.1f} kb/s",640*k+455,43,.72,WHITE)
            txt(canvas,f"{i}   {name}",20,469,.85,WHITE)
            txt(canvas,"Matched 480p30 hardware   /   AV1 at 800 kb/s   /   Source-frame alignment",740,469,.83,NOTE)
            for j in range(30):
                for k,stream in enumerate(streams):canvas[66:426,k*640:(k+1)*640]=img(stream[j],(640,360))
                if i=='01' and j==15:jpg('transport',canvas)
                output.write(canvas)
if __name__=='__main__':
    for action in sys.argv[1:] or ('loss','transport','live'):
        if action=='loss':loss()
        elif action=='transport':transport()
        elif action=='live':live('boardD-live1','camera-D')
        else:raise ValueError(action)
