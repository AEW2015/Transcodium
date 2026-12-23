"""K requester replay with synthetic AXI stalls, matching J's 540p source."""
import argparse
import csv
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from hashlib import sha256

from stage import HERE, ROOT, BUILD, SIZES, sha
import lpc7k as host
sys.path.insert(0,str(ROOT/'E/verify'))
from check_last import validate,require,CODECS,FF

SIM=BUILD/'obj/Vprobe'
OUT=BUILD/'capture'
PROFILES={h:i for i,(_,h) in enumerate(SIZES)}

def run(h,frames,scene):
    profile=PROFILES[h]
    w=SIZES[profile][0]
    name=f'{scene}-{h}p30'
    src=ROOT/'work'/f'{name}-{90 if h in [360,480] and scene=="01" else 30}.i420'
    n=w*h*3//2
    blocks=((w+63)//64)*((h+63)//64)*16
    beats=blocks*17//2
    stride=384 if h==1080 else 640
    ids=[host.frame_id((int(scene)<<24)|j,w,h,30,j==0) for j in range(frames)]
    args=[SIM]
    spec=[]
    with tempfile.TemporaryDirectory(dir=OUT) as work:
        dest=Path(work)
        with src.open('rb') as video:
            for j,fid in enumerate(ids):
                raw=video.read(n)
                require(len(raw)==n,'short native input')
                tiled=host.pack(raw,w,h)
                require(len(tiled)==3133440 and tiled[blocks*stride:]==b'\x80'*(3133440-blocks*stride),'incorrect transport padding')
                inp=dest/f'{j}.tiled'
                inp.write_bytes(tiled)
                spec.append(dict(height=h,scene=scene,index=j,fid=hex(fid),key=int(j==0),
                                 source=src.name,raw_sha256=sha256(raw).hexdigest(),
                                 input_sha256=sha256(tiled).hexdigest()))
                args.extend([inp,dest/f'{j}.env',hex(fid),'0'])
        env=os.environ.copy()
        env.pop('BAD_READBACK',None)
        proc=subprocess.run(args,text=True,capture_output=True,env=env,timeout=300)
        log=proc.stderr+proc.stdout
        (OUT/f'{name}.log').write_text(log)
        require(proc.returncode==0,log)
        pair=proc.stderr.strip().splitlines()
        require(len(pair)==2*frames,log)
        records=[]; packets=[]; checks=[]
        for j,row in enumerate(spec):
            for token,line in zip(['AXI','PASS'],pair[2*j:2*j+2]):
                tag,ident,*rest=line.split()
                require(tag==token and int(ident,16)==ids[j],'unexpected frame')
                row.update({k:int(v) for k,v in zip(rest[::2],rest[1::2])})
            require(row['generation']==j+1 and row['written']==row['verified']==beats and
                    row['prior']==(beats if j else 0) and row['writes']==beats*2 and
                    row['reads']==2*row['prior'],'wrong AXI counters')
            packet,check=host.parse_checked((dest/f'{j}.env').read_bytes(),ids[j])
            packets.append(packet); checks.append(check)
            records.append(dest/f'{j}.env.last')
            old=HERE.parent/'verify/build/capture'/f'{h}p30'/f'{j}.env'
            match=old.is_file() and scene=='01'
            if match:
                require(sha(old.parent/f'{j}.tiled')==row['input_sha256'],'changed input')
            row.update(packet_bytes=len(packet),check128=check,packet_sha256=sha256(packet).hexdigest(),
                       J_match=int((dest/f'{j}.env').read_bytes()==old.read_bytes()) if match else None,
                       J_last_match=int(sha(records[-1])==sha(Path(str(old)+'.last'))) if match else None)
        stream=OUT/f'{name}.obu'
        stream.write_bytes(b''.join(packets))
        result=validate(stream,w,h,checks,reference=records)
        print(f'PASS {name}, {frames} pictures, {result["last_bytes"]} decoded LAST bytes',flush=True)
        return dict(profile=profile,source=src.name,packets_bytes=sum(map(len,packets)),**result),spec

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--scene',default='01')
    parser.add_argument('--sizes',nargs='+',type=int,choices=PROFILES,default=[540,720,1080,360,480])
    parser.add_argument('--frames',type=int,default=5)
    a=parser.parse_args()
    require(0<int(a.scene)<17 and 1<=a.frames<=30,'bad scene / frames')
    for where,name in [(BUILD/'rtl','sources'),(BUILD,'monitor'),(BUILD,'binary')]:
        subprocess.run(['sha256sum','--check','--quiet',BUILD/f'{name}.sha256'],cwd=where,check=True)
    OUT.mkdir(parents=True,exist_ok=True)
    rows=[]; passed={}; failed={}
    for h in a.sizes:
        try:
            info,data=run(h,a.frames,a.scene)
            rows.extend(data)
            passed[h]=info
        except Exception as err:
            print(f'FAIL {h}: {err}',flush=True)
            failed[h]=str(err)
        if rows:
            with (HERE/'frames.csv').open('w') as f:
                writer=csv.DictWriter(f,fieldnames=list(rows[0]))
                writer.writeheader();writer.writerows(rows)
        result=dict(scope='Integrated G-style K AXI model, 83 1/3 MHz codec and AXI share rising edges. No board PHY or LPDDR4 controller.',
                 positive=passed,negative=failed,decoders=CODECS,decoder_sha256=sha(FF),simulator_sha256=sha(SIM),
                 frames_sha256=sha(HERE/'frames.csv') if rows else None,staging_sha256=sha(BUILD/'generation.json'),
                 telemetry_model='Synthetic read/write stalls and periodic blackouts',
                 sources={n:d for d,n in map(str.split,(BUILD/'sources.sha256').read_text().splitlines())},
                 monitor={n:d for d,n in map(str.split,(BUILD/'monitor.sha256').read_text().splitlines())})
        (HERE/'results.json').write_text(json.dumps(result,indent=2)+'\n')
    if failed:
        raise SystemExit(1)

if __name__=='__main__':
    main()
