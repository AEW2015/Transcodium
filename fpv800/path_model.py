"""Replay packet traces with service times from the matching PCIe transaction simulations."""
from score import *
import re
from collections import defaultdict
def cycles():
    rows=defaultdict(list)
    for line in (ROOT/'A/build/dma.log').read_text().splitlines():
        z=re.match('PASS frame ([0-9a-f]+) cycles (\\d+)',line)
        if z:
            code=int(z[1],16)>>56
            if code<5:rows['A',list(GEOM)[code]].append(int(z[2]))
    for name in ('check_unified','check_unified_1080'):
        buf=[]
        for line in (ROOT/f'B/build/{name}.log').read_text().splitlines():
            z=re.match('PASS frame 0 cycles (\\d+)',line)
            if z:buf.append(int(z[1]))
            k=re.match(r'^\d+ (\d+) \d+ \d+ \d+ [a-f0-9]{64}$',line)
            if k:
                h=int(k[1]); assert len(buf)=={360:1,480:1,540:2,720:2,1080:5}[h]
                rows['B',h].append(sum(buf));buf=[]
        assert not buf
    assert len(rows)==10 and all(len(rows['B',h])==3 for h in GEOM)
    return rows
def analyze(path):
    dst=path/'path.json'
    if dst.exists():return str(dst)+' cached'
    m=json.loads((path/'encode.json').read_text())
    u=json.loads((path/'scores.json').read_text())
    i=m['scene'];a=m['arch'];h=m['height'];w=m['width']
    cc=cycles()[a,h]
    duration=mean(cc)/250000
    assert 12<duration<75
    tt=m['source_frames'];count=len(tt)
    assert tt==list(range(30))
    _,arr=timing(tt,u['bytes'],[duration]*count)
    d=dict(simulated_requester_cycles=cc,service_ms=duration,finished_ms=arr,
         delay_ms=[t-j*1000/30 for j,t in enumerate(arr)])
    for k in [1000/30,50,2000/30]:
        tag='d'+str(round(k))
        frames=[min(bisect.bisect_right(arr,j*1000/30+k)-1,j) for j in range(count)]
        d[tag+'_source']=frames
        d[tag+'_late']=sum(x>k for x in d['delay_ms'])
        d[tag+'_blank']=frames.count(-1)
        d[tag+'_unused']=count-len(set(frames)-{-1})
        if k!=50:continue
        if frames==tt:
            v,s=u['held_vmaf'],u['held_ssim']
        else:
            pics=np.frombuffer(decode(path/'stream.obu',w,h),np.uint8).reshape(-1,SIZE)
            ref=(NATIVE/f'{i}-1080p30-30.i420').read_bytes()
            v,s=metrics(ref,pics,frames)
        d.update(d50_vmaf=v,d50_ssim=s)
    dst.write_text(json.dumps(d,indent=1))
    return f'{a} {h} {i} {duration:.3f} ms {mean(d["d50_vmaf"]):.2f} VMAF'
if __name__=='__main__':run([(p.parent,) for p in (E/'sim').glob('*/*/scores.json')],analyze,2)
