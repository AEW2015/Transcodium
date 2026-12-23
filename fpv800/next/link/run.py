"""Reuse the locked F/H DMA transport and exact same live camera path."""
from shared import *
from types import SimpleNamespace
import argparse,shutil,fcntl,time,contextlib
import numpy as np
class Gain:
    def __init__(self,label):
        self.policy=entry('sol')
        self.gain,_=code(label)
    def apply(self,x):
        buf,_=self.policy.apply(x)
        return buf,self.gain

def cases(d,app):
    class Trial(app.Trial):
        @property
        def native(self):return SimpleNamespace(read_bytes=lambda:native(self.idx,self.n))
    for label,i,n,live in trials(d):
        yield Trial(group(d,label,live),i,480,30,n,live,live)
def apply(d,app,prefixhash):
    app.E=TMP
    app.entry=Gain
    def info(t):
        assert prefixhash[t.idx]['n']==t.n
        return dict(native_sha256=prefixhash[t.idx]['hash'])
    app.input_record=info

def proof(d,app):
    ram()
    assert shutil.disk_usage(TMP).free>(3300 if d.get('camera') else 300)*1024**2
    assert int(Path('/proc/meminfo').read_text().split('MemAvailable:')[1].split()[0])>(8100000 if d.get('camera') else 4200000)
    receipt(d)
    assert digest(ROOT/'B/build/camera_area.so')=='9c0bf1581dc360a5a756cdc8c8dde0b02f190b1e8f536a3d6e5cb3f6739b293f'
    with source('01')[0].open('rb') as f:raw=np.frombuffer(f.read(SIZE),np.uint8)
    direct=app.Direct(W,H)
    assert direct.resize(raw)==app.convert(raw,W,H)
    result={}
    for t in cases(d,app):
        assert not t.target.exists() and not (N/'records'/t.target.relative_to(TMP)).exists(),t.target
        if t.live or t.idx in result:continue
        data=native(t.idx,t.n)
        result[t.idx]=dict(n=t.n,hash=sha256(data).hexdigest())
        for label in d['modes']:
            filtered,g=run_frame(Gain(label),data[:BYTES])
            assert filtered[W*H:]==data[W*H:BYTES]
            assert direct.tiler.pack(filtered).raw==app.mod.pack(filtered,W,H)
            gain,c=code(label)
            assert g==gain
            fid=app.mod.frame_id(encode_id(g,c,int(t.idx),0),W,H,key=True)
            assert fid==((33<<56)|(g<<48)|(c<<40)|(int(t.idx)<<24))
        print(t.idx,result[t.idx],flush=True)
        del data
        native.cache_clear()
    assert len(result)==len(d.get('scenes',PICS))
    return result

def execute(d,app,folder,config_hash):
    prefixhash=read(folder/'native.json')
    apply(d,app,prefixhash)
    previous=None; orig=app.mod.frame_id
    with (Path.home()/'.cache/lattice-camera/camera.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        assert app.PROOF.read_text().strip()==str(ROOT/d['route'])
        assert Path('/sys/module/lpc7/srcversion').read_text().strip()=='47704A471F952A5A2167B2B'
        assert os.uname().nodename=='geto' and Path('/sys/module/lpc7/refcnt').read_text().strip()=='0'
        prep=app.HostArea480()
        fd=os.open(app.NODE,os.O_RDWR|os.O_CLOEXEC|os.O_NOFOLLOW)
        try:
            is_h=d['a']=='H'
            with app.ddr_reader.session() if is_h else contextlib.nullcontext():
                for t in cases(d,app):
                    _,label,_=t.group.split('-')
                    gain,cost=code(label)
                    def frame_id(index,*args,**kwargs):
                        assert index>>48==gain and (index>>40)&255==0
                        return orig(index|(cost<<40),*args,**kwargs)
                    app.mod.frame_id=frame_id
                    if not t.live:native(t.idx,t.n)
                    previous=app.execute(fd,t,d['image'],prep,*([previous] if is_h else []))
                    p=t.target/'encode.json'; m=read(p)
                    assert m['image']==d['image'] and m['gain_code']==gain and m['entry']==label
                    m.update(cost_code=cost>>4,aq_code=cost&15,paced=d['paced'] and not t.live,guard=True,split=True,experiment=d['prefix'],round_lock=config_hash,session=folder.name,active_runner=digest(Path(__file__)))
                    save(p,m)
            fcntl.ioctl(fd,app.lpc7.LPC7_RESET)
        finally:
            app.mod.frame_id=orig
            os.close(fd)

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('route',type=Path);ap.add_argument('sha')
    ap.add_argument('arch');ap.add_argument('base',type=Path);ap.add_argument('prefix')
    ap.add_argument('--preflight',action='store_true')
    x=ap.parse_args()
    assert __debug__
    d=config(x.prefix);a=d['a']; h=checked(d)
    assert x.arch==a and x.route.resolve()==ROOT/d['route'] and x.sha==d['image']
    assert x.base.parent==N/'logs' and x.base.name.startswith('session-'+x.prefix+'-')
    app=import_module('next.link.paced'+a if d['paced'] else 'duel.run'+a+'.capture')
    app.E=TMP
    ram()
    if x.preflight:
        record=proof(d,app)
        save(x.base/'native.json',record)
        save(x.base/'preflight.json',dict(config=h,inputs=digest(x.base/'native.json')))
    else:
        assert read(x.base/'preflight.json')==dict(config=h,inputs=digest(x.base/'native.json'))
        execute(d,app,x.base,h)
if __name__=='__main__':main()
