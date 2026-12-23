"""Native LAST RTL with stalls, decoder comparison and D fixed-level replay."""
from pathlib import Path
import csv
import hashlib
import json
import os
import struct
import subprocess
import sys

for x in ('OPENBLAS_NUM_THREADS','OMP_NUM_THREADS','MKL_NUM_THREADS'):os.environ[x]='1'
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
BUILD=HERE/'build'
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/'D/keys'))
from B.encode import packet
from inspect_av1 import FF, CODECS, run_ffmpeg, filehash
import numpy as np

MODEL=BUILD/'obj_dir/Vfpv_last'
BASE=BUILD/'baseline/Vav1_fixed_tile'
FIELDS='frame input_rows stalled_mode_cycles zero y u yu v yv uv yuv ctx0 ctx1 ctx2 skip0 skip1 skip2'.split()
def sha(data):
    return hashlib.sha256(data).hexdigest()


def synth(w,h):
    # Neutral, all-skipped, isolated Y/U/V coefficients, mixed blocks,
    # then force a key with fresh unfavourable pixel values.
    area=w*h
    for i in range(9):
        frame=np.full(area*3//2,128,np.uint8)
        if i>=2:
            for k,(offset,size) in enumerate(((0,1),(area,2),(area*5//4,2))):
                if i<5 and k!=i-2:continue
                plane=frame[offset:offset+area//size**2].reshape(h//size,w//size)
                y,x=np.indices(plane.shape)
                mask=((x*size//16+2*(y*size//16)+3*k+i)%7)<(1 if i<5 else 3)
                plane[mask]=30 if i%2==0 else 210
        yield frame.tobytes()


def run(scene,w,h,q,period,count,src):
    stem=BUILD/f'{scene}-{h}-{q}'
    raw,tiles,level,orig,recon=[stem.with_suffix('.'+e) for e in ('i420','tiles','levels','plain','dec')]
    raw.write_bytes(src)
    assert len(src)==count*w*h*3//2
    proc=subprocess.run([MODEL,raw,str(w),str(h),'30',str(q),str(period),tiles],check=True,text=True,
                        stdout=subprocess.PIPE,env=dict(os.environ,B_STALLS='1',B_RECON=str(recon),E_TRACE=str(level)))
    stats=[dict(zip(FIELDS,map(int,line.split(',')),strict=True)) for line in proc.stdout.splitlines()]
    assert len(stats)==count
    subprocess.run([BASE,level,str(w),str(h),str(q),str(period),str(count),orig],check=True)
    blocks=((w+63)//64)*((h+63)//64)*16
    assert level.stat().st_size==count*blocks*180 and recon.stat().st_size==count*blocks*384
    expected=recon.read_bytes()
    out=[]
    e=bytearray()
    d=bytearray()
    with tiles.open('rb') as ef, orig.open('rb') as df:
        for i,r in enumerate(stats):
            n,t,first,key,rd,wr=struct.unpack('<6I',ef.read(24))
            m,plain_t=struct.unpack('<2I',df.read(8))
            assert i==r['frame'] and key==int(i%period==0)
            assert sum(r['ctx'+str(k)] for k in range(3))==blocks
            skipped=sum(r['skip'+str(k)] for k in range(3))
            assert skipped==(0 if key else r['zero'])
            assert rd==(0 if key else blocks*272) and wr==blocks*272
            z=packet(ef.read(n),w,h,q,key)
            b=packet(df.read(m),w,h,q,key)
            if key:assert z==b
            if scene=='synthetic' and i==1:assert skipped==blocks
            out.append(dict(scene=scene,height=h,q=q,**r,key=key,skipped=skipped,blocks=blocks,
                            bytes_skip=len(z),bytes_original=len(b),saved=len(b)-len(z),core_cycles=t,
                            first_byte_cycle=first,skip_obu_sha256=sha(z),original_obu_sha256=sha(b)))
            e+=z
            d+=b
        assert not ef.read(1) and not df.read(1)
    for name,obu in (('skip',e),('plain',d)):
        stem.with_suffix('.'+name+'.obu').write_bytes(obu)
        for codec in CODECS:
            ff=run_ffmpeg(FF,['-v','error','-c:v',codec,'-f','obu','-i','pipe:0',
                              '-map','0:v:0','-fps_mode','passthrough','-pix_fmt','yuv420p',
                              '-threads','1','-f','rawvideo','pipe:1'],bytes(obu))
            assert not ff.stderr and ff.stdout==expected,(scene,w,q,name,codec)
    proof=dict(scene=scene,width=w,height=h,q=q,period=period,frames=count,source_sha256=sha(src),
               packed_levels_sha256=filehash(level),reference_sha256=sha(expected),
               skip_obu_sha256=sha(e),original_obu_sha256=sha(d),reference_bytes=len(expected))
    print(scene,h,q,'PASS',sum(x['skipped'] for x in out),'skipped,',len(d)-len(e),'bytes saved',flush=True)
    return proof,out


def summarize(rows):
    keys=['blocks','skipped','bytes_skip','bytes_original','saved','stalled_mode_cycles']+FIELDS[3:]
    data=dict(frames=len(rows),**{k:sum(r[k] for r in rows) for k in keys})
    data.update(equal=sum(r['saved']==0 for r in rows),smaller=sum(r['saved']>0 for r in rows),
                larger=sum(r['saved']<0 for r in rows),savings_pct=round(100*data['saved']/data['bytes_original'],5))
    return data


def main():
    proofs=[]
    rows=[]
    def collect(*args):
        p,r=run(*args)
        proofs.append(p)
        rows.extend(r)
    for w,h,q in ((854,480,160),(640,360,160),(640,360,120)):
        collect('synthetic',w,h,q,6,9,b''.join(synth(w,h)))
    for i in range(1,17):
        scene=f'{i:02d}'
        with (ROOT/f'work/{scene}-480p30-30.i420').open('rb') as f:
            collect(scene,854,480,160,30,5,f.read(5*854*480*3//2))
    real=[r for r in rows if r['scene']!='synthetic']
    interesting=[r for r in real if not r['key']]
    files=[HERE/name for name in ('stage.py','build.sh','monitor.hpp','plain.cpp','instrument.py','verify_skip.py')]
    files+=[MODEL,BASE,BUILD/'driver.cpp']+sorted((BUILD/'rtl').glob('*.sv'))+sorted((BUILD/'plain').glob('*.sv'))
    assert all(filehash(p)==filehash(ROOT/'D/build/staged/rtl'/p.name) for p in (BUILD/'plain').glob('*.sv'))
    with (HERE/'frames.csv').open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    result=dict(status='PASS',decoders=CODECS,ffmpeg_sha256=filehash(FF),details_sha256=filehash(HERE/'frames.csv'),
                comparison='D entropy RTL replays identical retained levels from E. Both decoded surfaces must equal E LAST.',
                all=summarize(rows),files=summarize(real),inter_files=summarize(interesting),
                reference_bytes=sum(p['reference_bytes'] for p in proofs),tests=proofs,
                sha256={str(f.relative_to(HERE)):filehash(f) for f in files})
    (HERE/'results.json').write_text(json.dumps(result,indent=2)+'\n')
    print(result['inter_files'])


if __name__=='__main__':
    if not __debug__: raise RuntimeError('assertions required')
    main()
