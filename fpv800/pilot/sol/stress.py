"""Force class 5 on alternating ±32 and ±16 synthetic inter blocks."""
from pathlib import Path
import csv,hashlib,json,os,struct,subprocess,sys,tempfile
import numpy as np
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from B.encode import packet
from F.verify.check_last import validate
HERE=Path(__file__).resolve().parent
FF=Path(sys.executable).with_name('ffmpeg')
w,h=854,480
class Record:
    def __init__(self,p,i):self.p,self.i=p,i
    def read_bytes(self):
        with self.p.open('rb') as f:
            f.seek(self.i*487424)
            v=f.read(487424)
        assert len(v)==487424
        return v
def pictures():
    gen=np.random.default_rng(801327)
    y,x=np.indices((30,54))
    original=gen.integers(0,6,(30,54),dtype=np.uint8)*39+25
    for i in range(6):
        if i%3==0:field=original
        else:
            delta=np.choose((x+y+i)%4,[-2,2,-1,1])
            if i%3==2:delta=np.where((x+y)%2==0,2,-2)
            field=field[y,np.clip(x+delta,0,52)]
        luma=np.repeat(np.repeat(field,16,axis=1),16,axis=0)[:,:w]
        yield bytes([int(i%3==0),1,15,5])+luma.tobytes()+bytes([128])*(w*h//2)
    for i in range(24):
        # Alternate hard cut and inter. Pixel noise, carrier and sign shifts.
        if i%3==0:luma=gen.integers(16,236,size=(h,w),dtype=np.uint8)
        elif i%3==1:luma=np.roll(luma,32,axis=1)
        else:luma=251-luma
        chroma=gen.integers(16,241,size=w*h//2,dtype=np.uint8)
        yield bytes([int(i%4==0),1,15,5])+luma.tobytes()+chroma.tobytes()
if __name__=='__main__':
    core=HERE/'build/F11/obj/Vcore'
    with tempfile.TemporaryDirectory(dir=HERE/'build') as d:
        td=Path(d)
        out=td/'picture.obu'
        rec=td/'records'
        r=subprocess.run([core,'5','15','11'],input=b''.join(pictures()),capture_output=True,env={**os.environ,'RECORDS':str(rec)})
        print(r.stderr.decode(),r.returncode)
        if r.returncode:raise SystemExit(r.returncode)
        pos=0;checks=[];sizes=[]
        with out.open('wb') as f:
            while pos<len(r.stdout):
                length,cycles,first,key,rb,wb=struct.unpack_from('<6I',r.stdout,pos)
                checks.append(r.stdout[pos+24:pos+40][::-1].hex())
                pos+=40
                packet_bytes=packet(r.stdout[pos:pos+length],w,h,160,key)
                f.write(packet_bytes);sizes.append(len(packet_bytes))
                pos+=length
        assert len(checks)==30 and pos==len(r.stdout) and rec.stat().st_size==30*487424
        meta=validate(out,w,h,checks,ff=FF,reference=[Record(rec,i) for i in range(len(checks))])
        hits=np.array([list(map(int,r.split(',')[-8:])) for r in r.stderr.decode().splitlines()]).sum(axis=0).tolist()
        assert min(hits)>0 and sum(hits[2:6])==hits[6]
        meta.update(dict(zip('left32 right32 minus48 plus48 minus64 plus64 offset4 replayed'.split(),hits)))
        meta.update(max_bytes=max(sizes),rolling=sum(sizes),bytes=sizes,core=hashlib.sha256(core.read_bytes()).hexdigest())
        print(meta)
        (HERE/'results').mkdir(exist_ok=True)
        (HERE/'results/stress.json').write_text(json.dumps(meta,indent=2)+'\n')
