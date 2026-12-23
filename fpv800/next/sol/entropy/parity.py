"""Run the complete F codec and compare every tile, cycle count and LAST check."""
import sys,hashlib,struct,json,csv,subprocess,io,os
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent))
from measure import Policy,KeyPolicy,BASE,RAW,packet,w,h,size,sha
old=HERE.parent/'build/joint/obj/Vcore'
new=HERE/'build/obj/Vcore'

def main():
    out=[]
    for scene,n,gain,cost,aq in [('01',18,1,5,15),('02',6,5,0,0)]:
        ref=Path.home()/'Videos/certuspro-suite/unique/raw'/f'{scene}.i420'
        native=subprocess.check_output([*BASE,*RAW,ref,'-vf',f'scale={w}:{h}:flags=lanczos,setsar=1','-frames:v',str(n),'-threads','1','-f','rawvideo','-'])
        assert len(native)==n*size
        p=Policy(w,h);k=KeyPolicy(period=90,auto_cut=True)
        b=bytearray();keys=[]
        for i in range(n):
            raw=native[i*size:(i+1)*size]
            key=k.select((w,h),raw)
            yuv,g=p.apply(raw);assert g==5
            b.extend([key,gain]);b.extend(yuv)
            k.accept((w,h),key)
            keys.append(key)
        def run(core):
            t=subprocess.run([core,str(cost),str(aq)],input=b,stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True)
            return t.stdout,t.stderr
        with ThreadPoolExecutor(max_workers=2) as pool:
            before,after=list(pool.map(run,[old,new]))
        assert before==after,(scene,'RTL response or monitor counters differ')
        control=HERE.parent/'results'/f'a{aq}g{gain}c{cost}-90'/scene/'frames.csv'
        rows=list(csv.DictReader(control.read_text().splitlines()))
        src=io.BytesIO(after[0]);trace=[];digest=hashlib.sha256()
        for i,key in enumerate(keys):
            row=rows[i]
            length,cycles,first,key_flag,rb,wb=struct.unpack('<6I',src.read(24))
            check=src.read(16)[::-1].hex();tile=src.read(length);obu=packet(tile,w,h,160,key)
            assert (int(row['key']),int(row['cycles']),int(row['first']),row['last_check128'],int(row['bytes']))==(key_flag,cycles,first,check,len(obu))
            assert key==key_flag and wb==487424 and rb==(0 if key else wb)
            digest.update(obu)
            trace.append(dict(index=i,key=key_flag,clocks=cycles,first=first,bytes=len(obu),last=check))
        assert not src.read(1)
        out.append(dict(scene=scene,gain=gain,cost=cost,aq=aq,n=n,keys=[i for i,v in enumerate(keys) if v],obu=digest.hexdigest(),frames=trace))
        print('PASS scene',scene,'frames',n,'keys',out[-1]['keys'],'cycles, tile bytes, LAST checks, motion and CDF statistics identical',flush=True)
    (HERE/'parity.json').write_text(json.dumps(dict(before=sha(old),after=sha(new),tests=out),indent=2)+'\n')
if __name__=='__main__':main()
