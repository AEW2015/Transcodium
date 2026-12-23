"""Viewing copies of measured LFCPNX-100 AV1 encoder output. MP4s use H.264 for playback."""
import sys,json,subprocess,contextlib,csv
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from score import ROOT,BASE,SIZE,E,SCENES,sha,decode
from totals import jread
import numpy as np,cv2
cv2.setNumThreads(1)
D=ROOT/'C/results'
BG=(35,21,9); WHITE=(250,246,240);NOTE=(205,184,157);TEAL=(192,232,84); GOLD=(111,202,255);BLUE=(254,190,146); PINK=(180,155,255)
def txt(pic,text,x,y,size=.84,color=WHITE,weight=2):
    cv2.putText(pic,text,(x,y),cv2.FONT_HERSHEY_SIMPLEX,size,color,weight,cv2.LINE_AA)
def img(raw,wh):
    frame=np.frombuffer(raw,np.uint8).reshape(1620,1920)
    return cv2.resize(cv2.cvtColor(frame,cv2.COLOR_YUV2BGR_I420),wh,interpolation=cv2.INTER_AREA)
def jpg(name,f):
    assert cv2.imwrite(str(D/(name+'.jpg')),f,[cv2.IMWRITE_JPEG_QUALITY,94])
@contextlib.contextmanager
def mp4(dest,size,n):
    path=D/(dest+'.mp4')
    cmd=[*BASE,'-f','rawvideo','-pix_fmt','bgr24','-video_size',size,'-framerate','30','-i','-','-an','-c:v','libx264',
         '-threads','3','-crf','16','-preset','veryfast','-pix_fmt','yuv420p','-movflags','+faststart','-y',path]
    with subprocess.Popen(cmd,stdin=subprocess.PIPE) as p:
        try:yield p.stdin
        finally:p.stdin.close()
        if p.wait():raise RuntimeError('MP4 mux failed')
    r=subprocess.run([*BASE,'-i',path,'-progress','pipe:1','-f','null','-'],stdout=subprocess.PIPE,check=True,text=True)
    assert f'frame={n}' in r.stdout.splitlines()
    print(path.name,sha(path),'PASS',n,flush=True)
def get(folder):
    m=jread(folder/'encode.json')
    assert m['image'] and sha(folder/'stream.obu')==m['obu_sha256']
    rec=decode(folder/'stream.obu',m['width'],m['height'])
    assert len(rec)==len(m['source_frames'])*SIZE
    return m,np.frombuffer(rec,np.uint8).reshape(-1,SIZE)
def comparison():
    names=['Source  /  1080p','A   Intra  /  on-chip','B   LAST  /  external','C   LAST  /  on-chip']
    with mp4('hardware-comparison','1710x1120',len(SCENES)*30) as output:
        for i,name in SCENES.items():
            folders=[E/g/f'{a}-480p30'/i for g,a in [('board','A'),('board','B'),('boardC','C')]]
            meta,data=zip(*(get(d) for d in folders))
            assert len({m['native_sha256'] for m in meta})==1 and all(m['source_frames']==list(range(30)) for m in meta)
            src=np.memmap(meta[0]['source'],np.uint8,'r',offset=meta[0]['start']*SIZE,shape=(30,SIZE))
            canvas=np.full((1120,1710,3),BG,np.uint8)
            for k,(label,color) in enumerate(zip(names,(WHITE,BLUE,GOLD,TEAL))):
                x,y=856*(k%2),536*(k//2)
                txt(canvas,label,x+22,y+37,.9,color)
                if k:txt(canvas,f"480p30    {meta[k-1]['kbps']:6.1f} kb/s",x+510,y+37,.79,WHITE)
                else:txt(canvas,f'{i.upper()}   {name}',x+350,y+37,.80,NOTE)
            txt(canvas,'CERTUSPRO-NX     /     800 kb/s target     /     AV1 hardware packets aligned by input frame',20,1103,.80,NOTE)
            for j in range(30):
                for k,f in enumerate((src,*data)):
                    x,y=856*(k%2),536*(k//2)
                    canvas[y+54:y+534,x:x+854]=img(f[j],(854,480))
                canvas[1080:1118,1460:]=BG
                txt(canvas,f'{j+1:02d} / 30',1530,1103,.78,TEAL)
                if j==15 and i in ('01','03','16','cam'):jpg('board-'+i,canvas)
                output.write(canvas)
def decoder(path,w,h):
    cmd=[*BASE,'-c:v','libdav1d','-f','obu','-i',path/'stream.obu','-vf',
         f'crop={w}:{h}:0:0,scale=1920:1080:flags=bicubic,setsar=1','-fps_mode','passthrough','-threads','1',
         '-pix_fmt','yuv420p','-f','rawvideo','-']
    return subprocess.Popen(cmd,stdout=subprocess.PIPE)
def live(group='confirmC-ram1',name='camera-deadline'):
    folder,=(E/group).glob('?-480p30/cam')
    m=jread(folder/'encode.json')
    t=jread(folder/'scores.json')
    assert m['live'] and sha(folder/'stream.obu')==m['obu_sha256']
    source=np.memmap(m['source'],np.uint8,'r',shape=(m['timeline'],SIZE))
    canvas=np.full((698,1710,3),BG,np.uint8)
    txt(canvas,'CrossLinkU   /   Camera source',20,49,1.01)
    txt(canvas,m['arch']+'   /   On-chip LAST   /   480p30',876,49,1.01,TEAL)
    txt(canvas,'Hardware AV1 packets   /   Displayed at a modeled 50 ms deadline   /   Ideal 800 kb/s link',20,599,.89,NOTE)
    selected={k:j for j,k in enumerate(t['selected'])}
    with mp4(name,'1710x698',m['timeline']) as output,decoder(folder,854,480) as p:
        queue={-1:np.zeros((480,854,3),np.uint8)}
        for k,raw in enumerate(source):
            canvas[73:553,:854]=img(raw,(854,480))
            if k in selected:
                dec=p.stdout.read(SIZE)
                assert len(dec)==SIZE
                queue[k]=img(dec,(854,480))
            show=t['d50_source'][k]
            canvas[73:553,856:]=queue[show]
            queue={j:f for j,f in queue.items() if j>=show}
            canvas[612:]=BG
            frame=m['capture']['raw'][k]
            sec=(frame['dequeue_ns']-m['capture']['raw'][0]['dequeue_ns'])/1e9
            status='FRESH' if show==k else 'HELD' if show>=0 else 'BLANK'
            info=f"Source {k:03d}    {sec:5.2f} s"
            txt(canvas,info,20,664,.88)
            if k in selected:
                j=selected[k]
                txt(canvas,f"Ready {t['service_ms'][j]:5.1f} ms    Arrival {t['delay_ms'][j]:5.1f} ms    {t['bytes'][j]:4d} bytes",490,664,.82)
            else:txt(canvas,'Skipped on capture',500,664,.88,PINK)
            txt(canvas,status+('   '+f'{show:03d}' if show>=0 else ''),1445,664,.91,TEAL if show==k else GOLD)
            if k==m['timeline']//2:jpg({'confirmC-ram1':'live','boardC-endurance':'inline'}.get(group,name),canvas)
            output.write(canvas)
        assert not p.stdout.read(1) and p.wait()==0
def pilot():
    """Compare both sizes on the first eight seconds of each POV scene, in sync."""
    n=240
    with mp4('pov','1920x498',4*n) as output:
        for i in list(SCENES)[:4]:
            folders=[E/'boardC-full'/f'C-{h}p30'/i for h in (360,480)]
            meta=[jread(p/'encode.json') for p in folders]
            assert all(m['source_frames'][:n]==list(range(n)) and sha(d/'stream.obu')==m['obu_sha256'] for d,m in zip(folders,meta))
            src=np.memmap(meta[0]['source'],np.uint8,'r',shape=(n,SIZE))
            canvas=np.full((498,1920,3),BG,np.uint8)
            for k,(name,c) in enumerate(zip(['Source master   /   1080p','C   /   360p30','C   /   480p30'],[WHITE,BLUE,TEAL])):
                txt(canvas,name,640*k+21,45,1.,c)
            txt(canvas,f"{i}   {SCENES[i]}",21,473,.85,WHITE)
            txt(canvas,'On-chip LAST    /    Hardware AV1    /    Source-frame alignment    /    800 kb/s target',660,473,.84,NOTE)
            with contextlib.ExitStack() as stack:
                streams=[]
                for d,m in zip(folders,meta):
                    cmd=[*BASE,'-c:v','libdav1d','-f','obu','-i',d/'stream.obu','-vf',
                         f"crop={m['width']}:{m['height']}:0:0,scale=1920:1080:flags=bicubic,setsar=1",'-frames:v',str(n),
                         '-fps_mode','passthrough','-threads','1','-pix_fmt','yuv420p','-f','rawvideo','-']
                    streams.append(stack.enter_context(subprocess.Popen(cmd,stdout=subprocess.PIPE)))
                for j in range(n):
                    for k,raw in enumerate([src[j]]+[p.stdout.read(SIZE) for p in streams]):
                        canvas[68:428,k*640:(k+1)*640]=img(raw,(640,360))
                    if j==75:jpg('pov-'+i,canvas)
                    output.write(canvas)
                assert all(not p.stdout.read(1) and p.wait()==0 for p in streams)
if __name__=='__main__':
    for action in sys.argv[1:] or ('comparison','live','pilot'):
        {'comparison':comparison,'live':live,'pilot':pilot,'inline':lambda:live('boardC-endurance','camera-inline')}[action]()
