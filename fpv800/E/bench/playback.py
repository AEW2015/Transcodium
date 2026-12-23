"""Review copies aligned to the source timeline. Never use these transcodes for scoring."""
from pathlib import Path
import sys,contextlib,os
os.environ['OPENBLAS_NUM_THREADS']='1'
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from C.bench import videos as v
from C.bench.videos import SIZE,np,SCENES,jread,E,img,mp4,txt,jpg,BG,TEAL,NOTE,WHITE,GOLD,decoder,sha
v.D=ROOT/'E/results'
def cameras():
    """Independent recordings. Each row has its own camera input and timestamps."""
    profiles=[('boardF-live90','F9/90    On chip',TEAL),
              ('boardH-live90','H9/90    LPDDR4',GOLD)]
    name='cameras'; n=960
    canvas=np.full((1108,1710,3),BG,np.uint8)
    with mp4(name,'1710x1108',n) as output,contextlib.ExitStack() as stack:
        rows=[]
        for a,(group,label,color) in enumerate(profiles):
            folder,=(E/group).glob('?-480p30/cam')
            m,t=(jread(folder/f) for f in ('encode.json','scores.json'))
            assert m['live'] and m['timeline']==n and m['image'] and sha(folder/'stream.obu')==m['obu_sha256']
            src=np.memmap(m['source'],np.uint8,'r',shape=(n,SIZE))
            dec=stack.enter_context(decoder(folder,854,480))
            rows.append((m,t,src,dec,{k:j for j,k in enumerate(t['selected'])},{-1:np.zeros((480,854,3),np.uint8)}))
        for k in range(n):
            for a,((_,label,color),(m,t,src,p,selected,queue)) in enumerate(zip(profiles,rows)):
                off=a*554
                canvas[off:off+74]=BG
                seconds=(m['capture']['raw'][k]['dequeue_ns']-m['capture']['raw'][0]['dequeue_ns'])/1e9
                txt(canvas,f'Camera {a+1}    /    input {k+1:03d}    /    {seconds:5.2f} s',24,off+45,.90)
                canvas[off+74:off+554,:854]=img(src[k],(854,480))
                if k in selected:queue[k]=img(p.stdout.read(SIZE),(854,480))
                show=t['d50_source'][k]
                canvas[off+74:off+554,856:]=queue[show]
                for old in [j for j in queue if j<show]:del queue[old]
                status='fresh' if show==k else 'held' if show>=0 else 'blank'
                latency=f"{t['delay_ms'][selected[k]]:.1f} ms" if k in selected else 'skipped'
                txt(canvas,f'{label}   /   480p   /   {latency}   /   {status}',876,off+45,.86,color)
            if k==90:jpg(name,canvas)
            output.write(canvas)
        assert all(not row[3].stdout.read(1) and row[3].wait()==0 for row in rows)

def prefix(folder,w,h,n):
    import subprocess
    vf=f'crop={w}:{h}:0:0,scale=1920:1080:flags=bicubic,setsar=1'
    return subprocess.Popen([*v.BASE,'-c:v','libdav1d','-f','obu','-i',folder/'stream.obu','-vf',vf,
        '-fps_mode','passthrough','-threads','1','-frames:v',str(n),'-pix_fmt','yuv420p','-f','rawvideo','-'],stdout=subprocess.PIPE)
def compare(name,pairs,ids,n,excerpt=False):
    canvas=np.full((488,1920,3),BG,np.uint8)
    assert len(pairs)==2
    with mp4(name,'1920x488',n*len(ids)) as output:
        for i in ids:
            folders=[E/g/f'{g[5]}-{h}p30'/i for g,h,label in pairs]
            meta=[jread(d/'encode.json') for d in folders]
            score=[jread(d/'scores.json') for d in folders]
            assert len({(m['source'],m['start']) for m in meta})==1
            assert all(m['image'] and (m['timeline']>=n if excerpt else m['timeline']==n) and m['source_frames']==list(range(m['timeline'])) and sha(d/'stream.obu')==m['obu_sha256'] for d,m in zip(folders,meta))
            src=np.memmap(meta[0]['source'],np.uint8,'r',offset=meta[0]['start']*SIZE,shape=(n,SIZE))
            canvas[:]=BG
            txt(canvas,'Source    /    '+i+'   '+SCENES[i],20,40,.83)
            for k,(_,h,label) in enumerate(pairs):
                rate=.24*sum(score[k]['bytes'][:n])/n
                txt(canvas,f'{label}   {h}p    /    {rate:.0f} kb/s',660+k*640,40,.84,(TEAL,GOLD)[k])
            with contextlib.ExitStack() as stack:
                streams=[stack.enter_context(prefix(d,m['width'],m['height'],n) if excerpt else decoder(d,m['width'],m['height'])) for d,m in zip(folders,meta)]
                queues=[{-1:np.zeros((360,640,3),np.uint8)} for _ in streams]
                for j in range(n):
                    canvas[62:422,:640]=img(src[j],(640,360))
                    canvas[422:]=BG
                    txt(canvas,f'Frame {j+1:02d} / {n}    |    50 ms deadline',20,463,.80,NOTE)
                    for k,p in enumerate(streams):
                        queues[k][j]=img(p.stdout.read(SIZE),(640,360))
                        t=score[k];show=t['d50_source'][j]
                        x=640*(k+1)
                        canvas[62:422,x:x+640]=queues[k][show]
                        queues[k]={u:f for u,f in queues[k].items() if u>=show}
                        status='fresh' if show==j else 'held' if show>=0 else 'blank'
                        txt(canvas,f"{status}    {t['service_ms'][j]:.1f} ms ready    {t['delay_ms'][j]:.1f} ms link",x+20,463,.76,NOTE)
                    if j==n//2:jpg(name+'-'+i,canvas)
                    output.write(canvas)
                assert all(not p.stdout.read(1) and p.wait()==0 for p in streams)
if __name__=='__main__':
    for a in sys.argv[1:]:
        if a=='onchip':compare('pov-E',[('boardE-extended',h,'E   On chip') for h in [360,480]],['01','02','03','04'],90)
        elif a=='camera':v.live('boardE-live3','camera-E')
        elif a=='cameras':cameras()
        elif a=='stores':compare('stores-480',[('boardF-refresh-full',480,'F9/90   On chip'),('boardH-refresh-full',480,'H9/90   LPDDR4')],['01','02','03','04'],150,True)
        elif a=='motion':compare('motion-EF',[(f'board{b}-extended',480,name) for b,name in zip('EF',['E   Center','F   Motion'])],['01','02','03','04'],90)
        elif a=='sizes':compare('sizes-EJ',[('boardE',480,'E   On chip'),('boardJ',540,'J   On chip')],list(SCENES)[:-1],30)
        elif a=='cadence':compare('interval-E',[('boardE-extended',480,'Every 30'),('boardE-gop90',480,'Every 90')],['01','02','03','04'],90)
        elif a=='final':compare('piloting',[('boardF-refresh-full',480,'F9/90'),('boardJ-retest-full',540,'J90')],['01','02','03','04'],150,True)
        elif a in 'GHK':compare('memory-'+a,[('board'+('F' if a=='H' else 'E'),480,'On chip'),('board'+a,480,'LPDDR4')],list(SCENES)[:-1],30)
        else:raise ValueError(a)
