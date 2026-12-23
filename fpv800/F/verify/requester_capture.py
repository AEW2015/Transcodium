#!/usr/bin/env python3
"""Run the staged LPC7 requester simulation. Only writes below verify/build/."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys
import time

HERE=Path(__file__).resolve().parent
BUILD=HERE/"build"
WORK=HERE.parents[1]/"work"
OUT=BUILD/"capture"
SIM=BUILD/"obj_dir/Vprobe"
sys.path.insert(0,str(HERE.parent))
import lpc7f as c


def fixed_source():
    for file,cwd in (("binaries",HERE),("monitor",HERE),("sources",HERE.parent/"build/staged/rtl")):
        subprocess.run(["sha256sum","--check","--quiet",BUILD/f"{file}.sha256"],cwd=cwd,check=True)
    # pilot_scaler.sv contributes only the SP512K Verilator model. The
    # physical design uses hard memory, with neither scaler instantiated.
    mapped=HERE.parent/"build/map/inputs"
    if not mapped.exists() and __import__("os").environ.get("PREVIEW")=="1":mapped=HERE.parent/"build/staged/rtl"
    for line in (BUILD/"sources.sha256").read_text().splitlines():
        digest,name=line.split()
        if name not in ("rtl.f","pilot_scaler.sv"):
            if digest!=sha256((mapped/name).read_bytes()).hexdigest():
                raise ValueError("map and simulation inputs differ: "+name)


def picture(h,rate,index,key=False,reset=False,extra=0,corrupt=None):
    w=640 if h==360 else 854
    file=WORK/f"01-{h}p{rate}-{90 if rate==30 else 30}.i420"
    value=c.frame_id((1<<24)+index,w,h,rate,key) | extra
    return dict(height=h,width=w,fps=rate,source=file.name,index=index,key=int(key),
                reset=int(reset),fid=hex(value),corrupt=corrupt)


def scenarios():
    tests={}
    for h in (360,480):
        for rate in c.FPS:
            size=5 if rate==30 else 2
            tests[f"{h}p{rate}"]=[picture(h,rate,j,j%rate==0) for j in range(size)]
    tests["switch"]=[picture(h,rate,j,key,reset) for h,rate,j,key,reset in (
        (360,30,0,1,0),(360,30,1,0,0),(360,30,2,1,0),
        (480,30,3,1,0),(480,30,4,0,0),(480,30,5,1,1),(480,30,6,0,0),
        (360,15,7,1,0),(360,15,8,0,0),(360,15,9,1,1),(360,15,10,0,0))]
    first=picture(360,30,0,True)
    tests.update({
        "reject-cold-inter":[picture(360,30,0)],
        "reject-reset-inter":[first,picture(360,30,1,False,True)],
        "reject-reset-large":[picture(480,30,0,True),picture(480,30,1,False,True)],
        "reject-changed-size":[first,picture(480,30,1)],
        "reject-id-bit62":[picture(360,30,0,True,extra=1<<62)],
        "reject-unsupported-size":[picture(360,30,0,True,extra=2<<56)],
        "reject-early-pad":[picture(360,30,0,True,corrupt=384)],
        "reject-record-end":[picture(360,30,0,True,corrupt=639)],
        "reject-second-pad":[picture(480,30,0,True,corrupt=640+384)],
        "reject-stale-first":[first,picture(360,30,1,False,corrupt=384)],
        "reject-stale-last":[first,picture(360,30,1,False,corrupt=-1)],
        "reject-id-bit63":[picture(360,30,0,True,extra=1<<63)],
        "reject-last-record":[picture(480,30,0,True,corrupt=1792*640-1)],
        "reject-final-pad":[picture(480,30,0,True,corrupt=-1)],
    })
    return tests


def run(case):
    name,pictures=case
    negative=name.startswith("reject-")
    folder=OUT/name
    folder.mkdir(parents=True,exist_ok=True)
    cmd=[SIM]
    for j,spec in enumerate(pictures):
        w,h=spec["width"],spec["height"]
        stride=w*h*3//2
        with (WORK/spec["source"]).open("rb") as f:
            f.seek(stride*spec["index"])
            raw=f.read(stride)
        spec=dict(spec)
        spec["raw_sha256"]=sha256(raw).hexdigest()
        pictures[j]=spec
        tiled=c.pack(raw,w,h)
        if spec["corrupt"] is not None:
            tiled=bytearray(tiled)
            tiled[spec["corrupt"]]^=1
        input_path=folder/f"{j}.tiled"
        env=folder/f"{j}.env"
        env.unlink(missing_ok=True)
        Path(str(env)+".last").unlink(missing_ok=True)
        input_path.write_bytes(tiled)
        cmd.extend([input_path,env,spec["fid"],str(spec["reset"])])
    tic=time.monotonic()
    proc=subprocess.run(cmd,capture_output=True,text=True,timeout=300)
    elapsed=round(time.monotonic()-tic,3)
    (folder/"transcript.log").write_text(proc.stderr+proc.stdout)
    messages=proc.stderr.strip().splitlines()
    if negative:
        if (proc.returncode!=1 or not messages or not re.fullmatch(
                r"status error ticks=\d+ reads=\d+ returned=\d+ writes=\d+ status=81",messages[-1])
                or env.exists() or Path(str(env)+".last").exists()):
            raise ValueError(f"{name} invalid request did not fail safely: {proc.stderr[-500:]}")
        error=messages.pop()
        writes=int(re.search(r"writes=(\d+)",error)[1])
        late=name in ("reject-last-record","reject-final-pad","reject-second-pad","reject-stale-last")
        if not (0<=writes<=122880 and bool(writes)==late):
            raise ValueError(f"{name} wrong partial DMA count {writes}")
    elif proc.returncode:
        raise ValueError(f"{name} valid request failed: {proc.stderr[-500:]}")
    if len(messages)!=len(pictures)-int(negative):
        raise ValueError(f"{name} missing frame messages")
    for spec,line in zip(pictures,messages):
        tag,fid,*values=line.split()
        if tag!="PASS" or int(fid,16)!=int(spec["fid"],0):
            raise ValueError(f"{name} wrong response {line}")
        spec.update({k:int(v) for k,v in zip(values[::2],values[1::2])})
    result=dict(name=name,elapsed_s=elapsed,pictures=pictures,error=error if negative else None)
    (folder/"run.json").write_text(json.dumps(result,indent=2)+"\n")
    print(f"{name} PASS, {len(messages)} accepted, {int(negative)} rejected, {elapsed}s",flush=True)
    return result


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-j","--jobs",type=int,default=2)
    args=parser.parse_args()
    fixed_source()
    OUT.mkdir(parents=True,exist_ok=True)
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        results=list(pool.map(run,scenarios().items()))
    fixed_source()
    (OUT/"summary.json").write_text(json.dumps(results,indent=2)+"\n")
