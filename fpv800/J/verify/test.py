"""Requester test and independent decoder-equivalence checks for the J memory map."""
from hashlib import sha256
import csv
import json
from pathlib import Path
import subprocess
import sys

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
sys.path[:0]=[str(HERE.parent),str(ROOT/'E/verify')]
import lpc7j as codec
from check_last import validate, CODECS, FF, require, filehash

BUILD=HERE/'build'
SIM=BUILD/'obj/Vprobe'
GEOM={360:640,480:854,540:960}

def request(h,i,key,*,damage=False,extra=0,reset=False):
    w=GEOM[h]; n=w*h*3//2
    src=ROOT/'work'/f'01-{h}p30-{30 if h==540 else 90}.i420'
    with src.open('rb') as stream:
        stream.seek(i*n)
        raw=stream.read(n)
    require(len(raw)==n,'truncated input')
    fid=codec.frame_id((1<<24)|i,w,h,30,key)|extra
    tiled=codec.pack(raw,w,h)
    if damage:
        tile=bytearray(tiled)
        tile[2111*640+639]^=1
        tiled=bytes(tile)
    return dict(height=h,frame=i,key=int(key),reset=int(reset),fid=hex(fid),
                source=src.name,raw_sha256=sha256(raw).hexdigest()),tiled

def replay(name,cases,reject=False):
    out=BUILD/'capture'/name
    out.mkdir(parents=True,exist_ok=True)
    args=[SIM]
    for j,(desc,tiled) in enumerate(cases):
        src=out/f'{j}.tiled'; src.write_bytes(tiled)
        path=out/f'{j}.env'
        require(not path.exists(),'choose a fresh output directory')
        args.extend([src,path,desc['fid'],str(desc['reset'])])
    proc=subprocess.run(args,text=True,capture_output=True,timeout=180)
    log=proc.stderr+proc.stdout
    (out/'transcript.log').write_text(log)
    lines=proc.stderr.strip().splitlines()
    if reject:
        require(proc.returncode==1 and lines and lines[-1].endswith('status=81') and not path.exists(),log)
        print(name,lines[-1],flush=True)
        return lines[-1],[]
    require(proc.returncode==0 and len(lines)==len(cases),log)
    checks=[]; packets=[]; records=[]; rows=[]
    for j,(line,(desc,_)) in enumerate(zip(lines,cases)):
        token,idhex,*rest=line.split()
        require(token=='PASS' and int(idhex,16)==int(desc['fid'],0),'wrong response')
        desc.update({k:int(v) for k,v in zip(rest[::2],rest[1::2])})
        h=desc['height'];w=GEOM[h]
        beats=((w+63)//64)*((h+63)//64)*16*17
        require(desc['writes']==beats and desc['reads']==(0 if desc['key'] else beats),'bad memory volume')
        path=out/f'{j}.env'
        packet,check=codec.parse_checked(path.read_bytes(),int(idhex,16))
        records.append(out/f'{j}.env.last')
        checks.append(check); packets.append(packet)
        old=ROOT/'E/verify/build/capture'/name/f'{j}.env'
        desc.update(packet_bytes=len(packet),check128=check,packet_sha256=sha256(packet).hexdigest(),
                    E_match=int(old.read_bytes()==path.read_bytes()) if old.is_file() else None)
        rows.append(desc)
    stream=out/'stream.obu'
    stream.write_bytes(b''.join(packets))
    data=validate(stream,w,h,checks,reference=records)
    print(f'{name} PASS {len(rows)} pictures, {data["last_bytes"]} bytes against both decoders',flush=True)
    return data,rows

def main():
    for root,manifest in [(HERE.parent/'build/staged/rtl','sources'),(HERE,'monitor'),(HERE,'binary')]:
        subprocess.run(['sha256sum','--check','--quiet',BUILD/(manifest+'.sha256')],check=True,cwd=root)
    results={}; rows=[]; rejects={}
    for h in [540,360,480]:
        name=f'{h}p30'
        results[name],seq=replay(name,[request(h,i,i==0) for i in range(5)])
        rows.extend(seq)
    bad={
       'cold-inter':[request(540,0,False)],
       'unsupported-rate':[request(540,0,True,extra=8<<56)],
       'late-pad':[request(540,0,True,damage=True)],
       'size-alias':[request(360,0,True),request(540,1,False)],
       'restart-inter':[request(540,0,True),request(540,1,False,reset=True)]}
    for name,spec in bad.items():
        rejects[name],_=replay(name,spec,True)
    sources={name:sha for sha,name in map(str.split,(BUILD/'sources.sha256').read_text().splitlines())}
    mapped=HERE.parent/'build/map/inputs'
    checked={}
    if mapped.exists():
        for name,sha in sources.items():
            if name not in ('rtl.f','pilot_scaler.sv'):
                require(filehash(mapped/name)==sha,'disagrees with J map '+name)
                checked[name]=sha
    with (HERE/'frames.csv').open('w') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    out=dict(scope='RTL simulation only',results=results,requests=len(rows),rejects=rejects,
             simulator_sha256=filehash(SIM),ffmpeg_sha256=filehash(FF),decoders=CODECS,
             sources=sources,map_matching_sources=checked,
             monitor_sha256=filehash(BUILD/'monitor.sha256'),frames_sha256=filehash(HERE/'frames.csv'))
    (HERE/'results.json').write_text(json.dumps(out,indent=2)+'\n')

if __name__=='__main__':
    main()
