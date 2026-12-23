"""End-to-end synthetic test. Payload and source remain anonymous in RAM."""
from pathlib import Path
import sys,os,json,subprocess,csv,tempfile
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from pilot.astra.score import FF,RAW,DIMS,HERE,digest,refresh,trial
from pilot.astra.trace import shown

def anon(name,buf):
    fd=os.memfd_create(name)
    assert os.write(fd,buf)==len(buf)
    return Path(f'/proc/{os.getpid()}/fd/{fd}')

def save(d,key,obj):
    (d/(key+'.json')).write_text(json.dumps(obj))

def test(d,live=False):
    n=30
    pts=list(range(n))
    ticks=[j*1000/30 for j in pts]
    native=subprocess.check_output([*FF,'-f','lavfi','-i','testsrc2=size=854x480:rate=30','-frames:v',str(n),
        '-threads','1','-pix_fmt','yuv420p','-f','rawvideo','-'])
    cmd=[*FF,*RAW,DIMS,'-framerate','30','-i','pipe:0','-threads','1']
    source=anon('synthetic',subprocess.check_output([*cmd,'-vf','scale=1920:1080:flags=bicubic,setsar=1',
        '-pix_fmt','yuv420p','-f','rawvideo','-'],input=native))
    stream=anon('synthetic-obu',subprocess.check_output([*cmd,'-c:v','libaom-av1','-usage','realtime','-cpu-used','8',
        '-lag-in-frames','0','-b:v','250k','-f','obu','-'],input=native))
    (d/'stream.obu').symlink_to(stream)
    blob=stream.read_bytes(); pos=0;marks=[]
    while pos<len(blob):
        header=blob[pos]
        assert header&2
        if (header>>3)&15==2:marks.append(pos)
        pos+=1+int(bool(header&4));size=0;shift=0
        while True:
            v=blob[pos];pos+=1
            size|=(v&127)<<shift
            if v<128:break
            shift+=7
        pos+=size
    assert pos==len(blob)
    marks.append(pos)
    sizes=[b-a for a,b in zip(marks[:-1],marks[1:],strict=True)]
    assert len(sizes)==n and sum(sizes)==stream.stat().st_size
    if live:
        # Irregular USB dequeue intervals, two missing encoder submissions.
        order=[*range(3),2,*range(3,12),11,*range(12,n)]
        size=3110400
        ref=source.read_bytes()
        source=anon('live-source',b''.join(ref[i*size:(i+1)*size]for i in order))
        del ref
        pts=[index for index in range(len(order))if index not in (3,13)]
        n=len(order)
        assert [order[i]for i in pts]==list(range(30))
        ticks=[j*33.3+(j%4)*.24 for j in range(n)]
    link=0.;arrival=[];rows=[]
    for i,z in enumerate(sizes):
        start=round(ticks[pts[i]]*1e6)if live else i*10**9//30
        first=start+11_000_000
        head=(z//2 if i%3==1 else 0)
        done=first+(8_000_000 if head else 0)
        if head:link=max(link,first/1e6)+head/98
        link=max(link,done/1e6)+(z-head)/98
        arrival.append(link)
        rows.append(dict(frame=i,bytes=z,scheduled_ns=start,done_ns=done,first_ns=first,head_bytes=head))
    with (d/'stream.csv').open('w')as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]))
        w.writeheader();w.writerows(rows)
    meta=dict(net_kbps=784,arch='F',scene='01',width=854,height=480,fps=30,start=0,entry='synthetic',
        source=str(source),source_frames=pts,live=live,paced=not live,split=True,timeline=n,
        trace_sha256=digest(d/'stream.csv'),obu_sha256=digest(stream))
    if live:
        meta['capture']=dict(raw=[dict(dequeue_ns=round(x*1e6))for x in ticks])
        meta['scene']='cam'
    src=shown(pts,arrival,ticks)
    q=refresh(stream,source,pts,src)
    t=dict(bytes=sizes,selected=pts,arrival_ms=arrival,delay_ms=[a-ticks[k]for a,k in zip(arrival,pts,strict=True)],
         d50_source=src,d50_vmaf=q[:,0].tolist(),d50_neg=q[:,1].tolist(),d50_ssim=q[:,2].tolist())
    save(d,'encode',meta)
    save(d,'scores',t)
    save(d,'score',dict(src_sha256=digest(source),stream_sha256=digest(stream)))
    save(d,'quality',{p.name:digest(p)for p in d.iterdir()})
    result=trial(d,tasks=True,verify=True,control=True)
    stats=result['full']
    assert {'filter','current','track','copy'}==set(result['elapsed_ns'])
    assert stats['motion_tasks']['track_ref']==stats['track']['tasks']['track_ref']
    assert len(result['windows']['motion'])==1 and len(result['motion_elapsed_ns'])==1
    assert len(json.dumps(result))>0
    print('PASS synthetic',n,'ticks',stats['filter']['d50_vmaf'],stats['motion_tasks'])
if __name__=='__main__':
    with tempfile.TemporaryDirectory(dir=HERE)as tmp:test(Path(tmp),live='--live' in sys.argv)
