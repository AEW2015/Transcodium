#!/usr/bin/env python3
"""Offline experiments only. No driver imports, endpoint or board operations."""
from concurrent.futures import ThreadPoolExecutor
import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
import re
from statistics import median
import struct
import subprocess
import sys

HERE=Path(__file__).resolve().parent
BUILD=HERE/'build'
SOURCE=HERE.parent/'verify/build/capture'
EXE=BUILD/'obj_dir/Vprobe'
sys.path[:0]=[str(HERE.parent),str(HERE.parent/'verify')]
import lpc7c as c
from check_last import validate, scalar, require, filehash
import numpy as np

FRONT=480*1024
PREFIX=FRONT//8
SCHEDULES=[(0,0),(64,PREFIX),(64,0),(0,PREFIX),(32,0),(40,0),(48,0),
           (68,0),(80,0),(96,0),(32,PREFIX),(40,PREFIX),(68,PREFIX)]


def pack(tiled,blocks,pad):
    """Insert host-visible padding only after a full 96-word macroblock."""
    if not pad:
        return tiled
    data=np.full((blocks,384+pad*4),128,dtype=np.uint8)
    data[:,:384]=np.frombuffer(tiled,np.uint8,blocks*384).reshape(blocks,384)
    return data.tobytes()+bytes([128])*(c.H2C-data.nbytes)


def parse(env,fid,prefix):
    if not prefix:
        return c.parse_checked(env,fid)
    offset=prefix*8
    require(len(env)==c.C2H and env[:offset]==bytes(offset),"missing neutral prefix")
    magic,n,reserved=struct.unpack_from('<IIQ',env,c.C2H-16)
    require(offset<n<=c.C2H-16,"invalid prefix length")
    restored=env[offset:-16]+bytes(offset)+struct.pack('<IIQ',magic,n-offset,reserved)
    return c.parse_checked(restored,fid)


def process(job):
    profile,pad,prefix,n=job
    source=SOURCE/profile
    specs=json.loads((source/'run.json').read_text())['pictures'][:n]
    require(len(specs)==n,"fixture too short")
    label=f'{profile}-{pad}-{prefix}'
    folder=BUILD/label
    folder.mkdir(exist_ok=True)
    cmd=[EXE]
    for i,spec in enumerate(specs):
        blocks=960 if spec["height"]==360 else 1792
        input_file=folder/f'{i}.tiled'
        raw=(source/f'{i}.tiled').read_bytes()
        input_file.write_bytes(pack(raw,blocks,pad))
        cmd.extend([input_file,folder/f'{i}.env',spec['fid'],'0'])
    cmd.extend([f'+pad={pad}',f'+prefix={prefix}'])
    res=subprocess.run(cmd,text=True,capture_output=True,timeout=160)
    (folder/'run.log').write_text(res.stderr+res.stdout)
    require(res.returncode==0,f"{label}: {res.stderr[-400:]} {res.stdout[-400:]}")
    records=[]
    checks=[]
    references=[]
    stream=folder/'stream.obu'
    with stream.open('wb') as out:
        for i,(line,spec) in enumerate(zip(res.stderr.strip().splitlines(),specs,strict=True)):
            status,identity,*pairs=line.split()
            fid=int(spec['fid'],0)
            require(status=="PASS" and int(identity,16)==fid,"wrong result")
            counters={k:int(v) for k,v in zip(pairs[::2],pairs[1::2],strict=True)}
            require(counters['prefix_beats']==prefix,"prefix size differs")
            env=(folder/f'{i}.env').read_bytes()
            packet,check=parse(env,fid,prefix)
            refs=folder/f'{i}.env.last'
            require(check==scalar(refs.read_bytes()),"checksum mismatch")
            if not prefix and not pad:
                require(env==(source/f'{i}.env').read_bytes(),"baseline envelope changed")
                require(spec['cycles']==counters['cycles'],"baseline cycle count changed")
            out.write(packet)
            references.append(refs)
            checks.append(check)
            record=dict(profile=profile,pad=pad,prefix_bytes=8*prefix,index=i,key=spec['key'],
                        ms=round(counters['cycles']*4e-6,6),**counters,
                        stall_ms=round(counters['in_stalls']*4e-6,6),
                        after_input_ms=round((counters['cycles']-counters['end_input'])*4e-6,6),
                        bytes=len(packet),packet_sha256=sha256(packet).hexdigest(),
                        frame_check=check,source_sha256=spec['raw_sha256'])
            records.append(record)
    baseline=validate(stream,spec['width'],spec['height'],checks,reference=references)
    (folder/'verify.json').write_text(json.dumps(baseline,indent=2)+'\n')
    print(label,'PASS',n,'pictures, median',median(x['ms'] for x in records),'ms',flush=True)
    return records


def negative(case):
    name,extra,corrupt,empty=case
    folder=BUILD/f'reject-{name}'
    folder.mkdir(exist_ok=True)
    input_file=folder/'0.tiled'
    raw=(SOURCE/'480p30/0.tiled').read_bytes()
    buf=bytearray(pack(raw,1792,64))
    if corrupt is not None:
        buf[corrupt]^=1
    input_file.write_bytes(buf)
    target=folder/'bad.env'
    target.unlink(missing_ok=True)
    prime=name.startswith("stale")
    fid=c.frame_id(0,854,480,30,key=True)
    cmd=[EXE]
    if prime:
        prior=folder/'prior.tiled'
        prior.write_bytes(pack(raw,1792,64))
        cmd.extend([prior,folder/'prior.env',hex(fid),'0'])
        fid=c.frame_id(1,854,480,30,key=False)
    cmd.extend([input_file,target,hex(fid^extra),'0','+pad=64',f'+prefix={PREFIX}'])
    result=subprocess.run(cmd,text=True,capture_output=True,timeout=90)
    lines=result.stderr.strip().splitlines()
    require(lines and (not prime or lines[0].startswith("PASS ")),f"{name} setup failed")
    error=lines[-1]
    m=re.fullmatch(r'status error ticks=(\d+) reads=\d+ returned=\d+ writes=(\d+) status=81',error)
    require(result.returncode==1 and m and not target.exists(),f"{name} unexpected outcome {error}")
    count=int(m[2])*4
    require((count==0)==empty and count<=FRONT,f"{name} wrong bytes returned {count}")
    return dict(name=name,reported_status="0x81",zero_prefix_bytes_sent=count,payload_bytes_sent=0,
                completion=False,ticks=int(m[1]))


def save(name,rows):
    with (HERE/name).open('w') as f:
        wr=csv.DictWriter(f,fieldnames=list(rows[0]))
        wr.writeheader()
        wr.writerows(rows)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--quick',action='store_true')
    parser.add_argument('-j',type=int,default=2)
    parser.add_argument('--pictures',type=int,default=3)
    opt=parser.parse_args()
    subprocess.run(['sha256sum','--check','--quiet','build/binary.sha256'],cwd=HERE,check=True)
    jobs=[(f'{h}p30',pad,prefix,opt.pictures) for pad,prefix in SCHEDULES for h in (480,360)]
    jobs.extend((f'{h}p15',pad,prefix,3) for pad,prefix in SCHEDULES[:3] for h in (480,360))
    tests=[('first-pad',0,384,True),('first-pad-end',0,639,True),('second-pad',0,640+384,False),
           ('last-pad',0,-1,False),('cold',c.KEY,None,True),('upper-id',1<<62,None,True),
           ('size',2<<56,None,True),('stale-first-pad',0,384,True),('stale-last-pad',0,-1,False)]
    if opt.quick:
        jobs=[('480p30',0,0,2),('480p30',64,PREFIX,2)]
    with ThreadPoolExecutor(max_workers=opt.j) as pool:
        failures=list(pool.map(negative,tests))
        output=list(pool.map(process,jobs))
    flat=[row for rows in output for row in rows]
    summary=[]
    baseline={r['profile']:rows for rows in output for r in rows[:1] if not r['pad'] and not r['prefix_bytes']}
    for rows in output:
        first=rows[0]
        other=baseline[first['profile']]
        delta=[a['ms']-b['ms'] for a,b in zip(other,rows,strict=True)]
        matches=sum(a['packet_sha256']==b['packet_sha256'] for a,b in zip(other,rows,strict=True))
        summary.append(dict(profile=first['profile'],pad=first['pad'],prefix_bytes=first['prefix_bytes'],
                            n=len(rows),ms=median(x['ms'] for x in rows),
                            stall_ms=median(x['stall_ms'] for x in rows),
                            after_input_ms=median(x['after_input_ms'] for x in rows),
                            saved_ms=round(median(delta),6),identical_packets=matches))
    result=dict(status="PASS",scope="Offline Verilator only",frames=len(flat),schedules=len(summary),
                sha256=filehash(EXE),staged=json.loads((BUILD/'staged.json').read_text()),malformed=failures)
    print(result['status'],result['frames'],'pictures',len(failures),'negative controls')
    if not opt.quick:
        save('frames.csv',flat)
        save('sweep.csv',summary)
        (HERE/'results.json').write_text(json.dumps(result,indent=2)+'\n')


if __name__=="__main__":
    main()
