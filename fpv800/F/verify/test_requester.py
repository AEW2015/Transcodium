#!/usr/bin/env python3
"""Validate the exact requester-level RTL captures. Run requester_capture.py first."""
from collections import Counter
import csv
from hashlib import sha256
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

import requester_capture as capture
from requester_capture import c, OUT, BUILD, HERE
from check_last import validate, require, CODECS, FF, scalar, filehash


def host_negatives(env,fid):
    """Ensure mutated metadata and non-neutral transport padding are rejected."""
    count=0
    def must_fail(fn):
        nonlocal count
        try:
            fn()
        except ValueError:
            count+=1
            return
        raise RuntimeError("malformed adapter input accepted")
    n=struct.unpack_from("<I",env,c.C2H-12)[0]
    size=struct.unpack_from("<H",env,n-8)[0]
    require(size<n-32-c.PREFIX,"negative control requires nonzero tile padding")
    for offset in (c.C2H-16,c.C2H-12,c.C2H-1,n-16,n-6,n-5,n-4,n,n-33,0,c.PREFIX//2,c.PREFIX-1):
        damaged=bytearray(env)
        damaged[offset]^=1
        must_fail(lambda:c.parse_checked(bytes(damaged),fid))
    damaged=bytearray(env)
    damaged[n-8:n-6]=b"\0\0"
    must_fail(lambda:c.parse_checked(bytes(damaged),fid))
    must_fail(lambda:c.parse_checked(env[:-1],fid))
    must_fail(lambda:c.parse_checked(env,fid^1))
    must_fail(lambda:c.parse_checked(env,fid^c.KEY))
    must_fail(lambda:c.parse_checked(env,fid|(1<<62)))
    must_fail(lambda:c.frame_id(0,960,540))
    must_fail(lambda:c.frame_id(-1,640,360))
    must_fail(lambda:c.frame_id(1<<56,640,360))
    must_fail(lambda:c.frame_id(0,640,360,key=2))
    must_fail(lambda:c.frame_id(0,640,360,25))
    must_fail(lambda:c.pack(bytes(10),640,360))
    must_fail(lambda:c.pack(bytes(960*540*3//2),960,540))
    return count


def fixture(root,name,rows,stream,corrupt=False):
    folder=root/("F-"+name)/"01"
    folder.mkdir(parents=True,exist_ok=True)
    (folder/"stream.obu").write_bytes(stream)
    first=rows[0]
    with (folder/"stream.csv").open("w") as f:
        writer=csv.DictWriter(f,fieldnames="frame frame_id bytes requests key q read_bytes write_bytes last_check128".split())
        writer.writeheader()
        for i,row in enumerate(rows):
            value=row["last_check128"]
            if corrupt and i==1:
                value=f"{int(value,16)^1:032x}"
            writer.writerow(dict(frame=i,frame_id=int(row["fid"],0),bytes=row["bytes"],requests=1,
                                 key=row["key"],q=160,read_bytes=0,write_bytes=0,last_check128=value))
    meta=dict(arch="F",width=first["width"],height=first["height"],fps=first["fps"],scene="01",
              source_frames=list(range(len(rows))),simulation_fixture=True,
              obu_sha256=filehash(folder/"stream.obu"),trace_sha256=filehash(folder/"stream.csv"))
    (folder/"encode.json").write_text(json.dumps(meta,indent=2))


def cli(root,expect):
    proc=subprocess.run([sys.executable,"-B",HERE/"check_last.py",root,"-j","2","--expect",str(expect)],
                        capture_output=True,text=True,timeout=30)
    if not proc.stdout:
        raise ValueError(proc.stderr)
    return proc.returncode,json.loads(proc.stdout)


def verify():
    capture.fixed_source()
    successful=[]
    rejected={}
    reports={}
    scenarios=capture.scenarios()
    cases=json.loads((OUT/"summary.json").read_text())
    require([case["name"] for case in cases]==list(scenarios),"missing scenario")
    controls=0
    run_sources={}
    with tempfile.TemporaryDirectory(dir=BUILD) as scratch:
        good,bad=Path(scratch)/"good",Path(scratch)/"bad"
        for case in cases:
            name=case["name"]
            directory=OUT/name
            rows=case["pictures"]
            require(len(rows)==len(scenarios[name]),"incomplete request set")
            for spec,row in zip(scenarios[name],rows):
                require(all(row[k]==v for k,v in spec.items()),"request differs from scenario")
            if name.startswith("reject-"):
                require(case["error"] and case["error"].endswith("status=81"),"bad negative result")
                rejected[name]=case["error"]
                rows=rows[:-1]
            else:
                require(case["error"] is None,"unexpected failure")
            sections=[]
            for j,row in enumerate(rows):
                w,h=row["width"],row["height"]
                key=row["key"]
                raw_file=capture.WORK/row["source"]
                run_sources.setdefault(row["source"],None)
                stride=w*h*3//2
                with raw_file.open("rb") as src:
                    src.seek(stride*row["index"])
                    raw=src.read(stride)
                require(sha256(raw).hexdigest()==row["raw_sha256"],"native input changed")
                require((directory/f"{j}.tiled").read_bytes()==c.pack(raw,w,h),"tiled input changed")
                fid=int(row["fid"],0)
                env=(directory/f"{j}.env").read_bytes()
                require(row["prefix_beats"]==61440,"wrong number of zero output beats")
                require(row["first_offer"]<row["end_sink"]<row["first_payload"],"early payload")
                if name in ("360p30","480p30") and j==0:
                    previous=HERE.parents[1]/"C/latency/build"/f"{name}-64-61440"/f"{j}.env"
                    require(env==previous.read_bytes(),"unmodified key differs from simulated schedule")
                packet,check=c.parse_checked(env,fid)
                require(packet==c.parse(env,fid) and (packet[2]==10)==bool(key),"packet flag mismatch")
                reference=directory/f"{j}.env.last"
                require(scalar(reference.read_bytes())==check,"scalar check and RTL disagree")
                require(row["tx_stalls"]>0 and row["reordered"]>0,"missing backpressure or reorder")
                require(row["writes"]==(16320 if h==360 else 30464),"wrong write count")
                require(row["reads"]==(0 if key else row["writes"]),"wrong read count")
                require(row["rd_holds"]==0 if key else row["ring_stalls"]+row["in_stalls"]+row["rd_holds"]>0,"missing backpressure")
                n=struct.unpack_from("<I",env,c.C2H-12)[0]
                size=struct.unpack_from("<H",env,n-8)[0]
                if not controls and size<n-32-c.PREFIX:
                    controls=host_negatives(env,fid)
                row.update(case=name,bytes=len(packet),last_check128=check,tile_bytes=size,
                           env_sha256=sha256(env).hexdigest(),last_sha256=filehash(reference))
                successful.append(row)
                if j==0 or rows[j-1]["height"]!=h or row["reset"]:
                    require(key,"reference discontinuity without key")
                    sections.append([])
                sections[-1].append((row,packet,reference))
            for part,section in enumerate(sections):
                segment=[x[0] for x in section]
                stream=b"".join(x[1] for x in section)
                refs=[x[2] for x in section]
                streamfile=directory/f"section-{part}.obu"
                streamfile.write_bytes(stream)
                label=name if len(sections)==1 else f"{name}-{part}"
                start=segment[0]
                receipt=validate(streamfile,start["width"],start["height"],
                                 [r["last_check128"] for r in segment],reference=refs)
                receipt.update(keys=sum(r["key"] for r in segment),reads=sum(r["reads"] for r in segment),
                               writes=sum(r["writes"] for r in segment),read_holds=sum(r["rd_holds"] for r in segment),
                               tx_stalls=sum(r["tx_stalls"] for r in segment))
                reports[label]=receipt
                if name[0].isdigit():
                    fixture(good,name,segment,stream)
                    if name=="360p30":
                        fixture(bad,name,segment,stream,True)
        code,output=cli(good,8)
        require(code==0 and output["status"]=="PASS",f"checker CLI failure {output['issues']}")
        require(output["groups"][str(good)]["pictures"]==22,"incomplete CLI check")
        code,bad_output=cli(bad,1)
        require(code==1 and len(bad_output["issues"])==1 and
                "frame 1 LAST check mismatch" in next(iter(bad_output["issues"].values())),"undetected check mutation")
    totals=Counter()
    for report in reports.values():
        totals.update({k:report[k] for k in ("pictures","keys","last_bytes","reads","writes","read_holds","tx_stalls")})
    require(controls and totals["pictures"]==38 and len(rejected)==14,"incomplete coverage")
    with (HERE/"frames.csv").open("w") as data:
        writer=csv.DictWriter(data,fieldnames=list(successful[0]))
        writer.writeheader()
        writer.writerows(successful)
    for name in run_sources:
        run_sources[name]=filehash(capture.WORK/name)
    evidence=["requester.cpp","probe.sv","check.c","build.sh","requester_capture.py","test_requester.py",
              "check_last.py","frames.csv","../lpc7f.py","../../review/last.py","../../B/encode.py"]
    records={f:filehash(HERE/f) for f in evidence}
    mapped={n:d for d,n in [line.split() for line in (BUILD/"sources.sha256").read_text().splitlines()]
            if n not in ("rtl.f","pilot_scaler.sv")}
    bins={n:d for d,n in [line.split() for line in (BUILD/"binaries.sha256").read_text().splitlines()]}
    result=dict(status="PASS",evidence="Verilator LPC7 requester with passive internal LAST observation",
                decoders=CODECS,ffmpeg_sha256=filehash(FF),totals=totals,host_rejections=controls,
                checker_cli=dict(matched_pictures=22,matched_profiles=8,
                                 mutated_check_rejected=True,wall_s=output["wall_s"]),
                rejected=rejected,reports=reports,source_sha256=run_sources,artifact_sha256=records,
                elaborated_map_sha256=mapped,binaries_sha256=bins)
    (HERE/"results.json").write_text(json.dumps(result,indent=2)+"\n")
    print(json.dumps(dict(status=result["status"],totals=totals,rejected=len(rejected),
                          host_rejections=controls,checker_cli=result["checker_cli"]),indent=2))


if __name__=="__main__":
    verify()
