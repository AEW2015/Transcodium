"""Offline microbenchmark. Construct synthetic LPC7 completions without opening any device."""
from pathlib import Path
from functools import lru_cache
from types import FunctionType, SimpleNamespace
import ctypes as ct, sys, os, struct, json, csv, random, time, statistics
from hashlib import sha256
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT.parent/'linux'))
import lpc7
from F import lpc7f
from H import lpc7h
from E.adapter import reader
N=lpc7.ENVELOPE_BYTES
assert __debug__ and N==524288
MODS={'F':lpc7f,'H':lpc7h}
CLOCK=time.monotonic_ns

def wrapper(mod):
    # Run the exact same parse_checked code. Specialize only its packet
    # formatter with a cache of headers derived by the original formatter.
    @lru_cache(maxsize=2)
    def parts(w,h,q,key):
        a=mod._encoder.packet(b'',w,h,q,key)
        head=16 if key else 3
        assert a[head-1]==0x32 and a[head]==len(a)-head-1
        return a[:head],a[head+1:]
    def packet(tile,w,h,q,key):
        pre,hdr=parts(w,h,q,key)
        return pre+mod._encoder.leb(len(hdr)+len(tile))+hdr+tile
    fn=mod.parse_checked
    emit=FunctionType(fn.__code__,{**fn.__globals__,'_encoder':SimpleNamespace(packet=packet)})
    return emit,packet

def fixture(mod,fid,size):
    # The AV1 tile contents are opaque to the envelope checks. This synthetic
    # payload is never passed to a decoder or counted in any quality metric.
    env=bytearray(N)
    n=mod.PREFIX+32+(size+7)//8*8
    env[mod.PREFIX:mod.PREFIX+size]=bytes([size%255+1])*size
    env[n-32:n-16]=bytes(range(16))
    struct.pack_into('<QHBBI',env,n-16,fid,size,int(bool(fid&mod.KEY)),160,0x43383030)
    struct.pack_into('<IIQ',env,N-16,0x37525043,n,0)
    return bytes(env)

def checks(mod):
    emit,packet=wrapper(mod)
    asserts=0
    for key in (True,False):
        for n in range(1,8193):
            tile=b'V'*n
            assert packet(tile,854,480,160,key)==mod._encoder.packet(tile,854,480,160,key)
        fid=mod.frame_id(1,854,480,30,key=key)
        for n in (1,7,8,9,127,128,3261,3264,3283,8192):
            env=fixture(mod,fid,n)
            stock=mod.parse_checked(env,fid)
            end=mod.PREFIX+32+(n+7)//8*8
            assert emit(bytearray(env),fid)==stock==mod.parse_checked(bytearray(env),fid)
            checks=(0,mod.PREFIX-1,end-16,end-8,end-6,end-5,end-4,end,N-17,N-16,N-12,N-8,N-1)
            if n%8:checks=checks+(mod.PREFIX+n,)
            for i in checks:
                x=bytearray(env)
                x[i]^=0x80
                for fn,y in ((mod.parse_checked,bytes(x)),(mod.parse_checked,x),(emit,x)):
                    try:fn(y,fid)
                    except ValueError:pass
                    else:raise AssertionError((n,i))
                asserts+=1
    return dict(header_cases=2*8192,valid=20,rejections=asserts)

def observed(a):
    data=[]
    src=ROOT/'again/records'/('focus'+a+'-g001c5q15e-full')/(a+'-480p30')
    for fn in sorted(src.glob('*/stream.csv')):
        with fn.open() as f:
            for row in csv.DictReader(f):
                data.append((int(row['frame_id']),int(row['bytes']),int(row['produced_ns'])-int(row['ioctl_end_ns'])))
    assert len(data)==14850
    return data

def stats(v):
    v=sorted(v)
    return {lab:round(v[int((len(v)-1)*q)]/1000,3) for lab,q in (('p50_us',.5),('p95_us',.95),('p99_us',.99))}

def run(a,mode,reps):
    mod=MODS[a]
    rows=observed(a)
    opts=['stock','fresh','reuse','cached','fresh_cached']
    cache=wrapper(mod)[0]
    rng=random.Random(80)
    raw=ct.create_string_buffer(N)
    fixed=bytearray(N)
    rec={k:[] for k in opts}
    pre={k:[] for k in opts}
    req=bytearray(lpc7.FRAME.size)
    # Prior completion remains referenced until the next submit returns.
    previous={k:None for k in opts}
    for i in range(-20,reps):
        fid,length,_=rows[(i*97)%len(rows)]
        tile_len=length-len(mod._encoder.packet(b'',854,480,160,bool(fid&mod.KEY)))-1
        assert tile_len>0
        env=fixture(mod,fid,tile_len)
        expected=mod.parse_checked(env,fid)
        assert len(expected[0])==length
        rng.shuffle(opts)
        for k in opts:
            use_cached=k.endswith('cached')
            parse=cache if use_cached else mod.parse_checked
            original=k in ('stock','cached')
            tick=CLOCK()
            if original:
                addr=ct.addressof(raw)
                ct.memset(addr,0,N)
            else:
                body=fixed if k=='reuse' else bytearray(N)
                addr=ct.addressof(ct.c_char.from_buffer(body))
                if k=='reuse':ct.memset(addr,0,N)
            charge=CLOCK()-tick
            # Stand-in for an ioctl copying the complete result into user memory.
            ct.memmove(addr,env,N)
            lpc7.FRAME.pack_into(req,0,2,addr,fid,124,2,0,287744,131072)
            if mode=='idle':time.sleep(.001)
            begin=CLOCK()
            ip,op,f,dma,status,_,count,end=lpc7.FRAME.unpack(req)
            if (ip,op,f,status,count,end)!=(2,addr,fid,2,287744,N//4):raise ValueError('bad LPC7 completion')
            sub=lpc7.Upper(fid,dma,raw.raw if original else body,begin,begin,end)
            previous[k]=sub
            if sub.c2h_words!=131072:raise RuntimeError('unexpected transfer length')
            out=parse(sub.envelope,fid)
            elapsed=CLOCK()-begin
            assert out==expected and bytes(sub.envelope)==env
            if a=='H':assert reader._completion(sub,None)==fid
            if i>=0:
                rec[k].append(elapsed)
                pre[k].append(charge)
    return dict(frames=reps,observed=stats([x[2] for x in rows]),
        variants={k:dict(post=stats(rec[k]),before=stats(pre[k]),aggregate=stats([x+y for x,y in zip(rec[k],pre[k])])) for k in opts})

if __name__=='__main__':
    d=dict(cpu=list(os.sched_getaffinity(0)),checks={a:checks(m) for a,m in MODS.items()})
    for mode,n in [('hot',800),('idle',150)]:
        d[mode]={a:run(a,mode,n) for a in MODS}
        for a in MODS:
            print(mode,a,{k:v['post']['p95_us'] for k,v in d[mode][a]['variants'].items()},flush=True)
    (HERE/'host.json').write_text(json.dumps(d,indent=2)+'\n')
