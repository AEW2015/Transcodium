"""Exclude a single complete picture and compare the resulting pictures to the intact decode."""
from score import *
from pathlib import Path
from totals import savecsv
def check(name,h,idx):
    group='key6' if name=='B6' else 'sim'
    p=E/group/f'{name[0]}-{h}p30'/idx
    log=list(csv.DictReader((p/'stream.csv').open()))
    a=9
    w=GEOM[h]
    orig=p/'stream.obu'
    baseline=decode(orig,w,h)
    assert len(baseline)==SIZE*30
    cut=sum(int(x['bytes']) for x in log[:a])
    next_packet=cut+int(log[a]['bytes'])
    payload=orig.read_bytes()
    assert payload[cut:cut+2]==payload[next_packet:next_packet+2]==b'\x12\0'
    with TemporaryDirectory(dir=ROOT/'work') as tmp:
        missing=Path(tmp)/'hole.obu'
        missing.write_bytes(payload[:cut]+payload[next_packet:])
        test=decode(missing,w,h)
        assert len(test)==SIZE*29 and decode(missing,w,h,'libaom-av1')==test
        replay=test[:a*SIZE]+test[(a-1)*SIZE:a*SIZE]+test[a*SIZE:]
    assert replay[:a*SIZE]==baseline[:a*SIZE]
    differences=[j for j in range(a,30) if baseline[j*SIZE:(j+1)*SIZE]!=replay[j*SIZE:(j+1)*SIZE]]
    recovery=max(differences,default=a)+1
    assert recovery<={'A':10,'B6':12,'B':30}[name]
    src=path(idx,1080,30,30).read_bytes()
    data=np.frombuffer(replay,np.uint8).reshape(30,-1)
    v,s=metrics(src,data,list(range(30)))
    return dict(profile=name,lines=h,scene=idx,excluded_frame=a,changed=len(differences),last_changed=recovery-1,affected_ms=1000*(recovery-a)/30,
            intact_vmaf=json.loads((p/'score.json').read_text())['held_vmaf'],loss_vmaf=mean(v),loss_ssim=mean(s),
            changed_ids=' '.join(str(j) for j in differences),test_sha=hashlib.sha256(replay).hexdigest())
def one_task(x):return check(*x)
if __name__=='__main__':
    import multiprocessing as mp
    tasks=[(a,h,i) for a in ('A','B','B6') for h in (360,480) for i in list(SCENES)[:-1]]
    with ProcessPoolExecutor(3,mp_context=mp.get_context('spawn')) as e:
        rows=list(e.map(one_task,tasks))
    savecsv(ROOT/'reports/loss-by-clip.csv',rows)
    out=[]
    for name in ('A','B','B6'):
        for h in (360,480):
            s=[x for x in rows if x['profile']==name and x['lines']==h]
            assert len(s)==16
            out.append(dict(design=name[0],lines=h,period={'B':30,'A':1,'B6':6}[name],intact=mean(q['intact_vmaf'] for q in s),
                lost=mean(q['loss_vmaf'] for q in s),frames_changed=mean(q['changed'] for q in s),max_ms=max(q['affected_ms'] for q in s)))
            print(out[-1])
    savecsv(ROOT/'reports/loss.csv',out)
