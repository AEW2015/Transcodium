#!/usr/bin/env python3
"""Validate periodic, requested and cut-boundary AV1 keyframes in D board receipts."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor,as_completed
import csv
from hashlib import sha256
import json
from pathlib import Path
import re
from statistics import mean,median
import sys
import time

import numpy as np
from inspect_av1 import (HERE,ROOT,WIDTH,HEIGHT,CW,CH,STRIDE,RATE,CHECK_BYTES,CODECS,FF,LIB,
                         require,filehash,header_trace,check_trace,decode,intact_decode,seek_checks)

PROFILE="D-480p30"
LOST=9
FILES=[f"{i:02d}" for i in range(1,17)]
SCHEDULES={
    "boardD":[0],
    "boardD-key1":list(range(30)),
    "boardD-key6":[0,6,12,18,24],
    "boardD-key15":[0,15],
    "boardD-repair":[0,11],
}
CUT={"boardD-extended":[0,30,60],"boardD-cut":[0,30,45,75]}


def write_json(name,obj):
    tmp=HERE/(name+".tmp")
    tmp.write_text(json.dumps(obj,indent=2,allow_nan=False)+"\n")
    tmp.replace(HERE/name)


def write_csv(name,rows):
    tmp=HERE/(name+".tmp")
    with tmp.open("w",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    tmp.replace(HERE/name)


def inputs(directory,group,scene,keys,n):
    meta=json.loads((directory/"encode.json").read_text())
    for name,expected in dict(arch='D',width=WIDTH,height=HEIGHT,fps=RATE,timeline=n,
                              scene=scene,live=False,source_frames=list(range(n)),keys=keys).items():
        require(meta[name]==expected,f"wrong {name}: {meta[name]!r}")
    expected_start=405 if group in CUT else 40 if scene=="cam" else 0
    require(meta["start"]==expected_start,"source offset")
    require(meta["adapter"]==filehash(ROOT/"D/lpc7d.py"),"adapter hash differs")
    path=directory/"stream.csv"
    require(filehash(path)==meta["trace_sha256"],"CSV hash differs")
    with path.open() as f:
        rows=list(csv.DictReader(f))
    require(len(rows)==n,"frame count")
    payload=(directory/"stream.obu").read_bytes()
    require(sha256(payload).hexdigest()==meta["obu_sha256"],"bitstream digest differs")
    source_number=17 if scene=="cam" else int(scene)
    offset=0
    packets=[]
    checks=[]
    for j,row in enumerate(rows):
        key=int(j in keys)
        require(int(row["frame"])==j and int(row["key"])==key,f"frame {j} sequence or key bit")
        # The profile at 854x480p30 is 1. Bit 61 requests a key.
        fid=(key<<61)|(1<<56)|(source_number<<24)|j
        require(int(row["frame_id"])==fid,f"frame {j} requested profile, key, scene or ordinal")
        require(int(row["requests"])==1 and int(row["q"])==160,f"frame {j} transport or Q")
        require(int(row["read_bytes"])==int(row["write_bytes"])==0,f"frame {j} off-chip reference")
        length=int(row["bytes"])
        require(3<length<=8300 and offset+length<=len(payload),f"frame {j} size")
        packets.append(payload[offset:offset+length])
        offset+=length
        value=row["last_check128"]
        require(re.fullmatch("[0-9a-f]{32}",value),f"frame {j} missing hardware LAST check")
        checks.append(value)
    require(offset==len(payload),"unaccounted OBU bytes")
    return meta,rows,payload,packets,checks


def visible(frame):
    """Top-left crop of full coded I420, retaining all three visible planes."""
    ybytes=CW*CH
    y=frame[:ybytes].reshape(CH,CW)[:HEIGHT,:WIDTH]
    uv=frame[ybytes:].reshape(2,CH//2,CW//2)[:,:HEIGHT//2,:WIDTH//2]
    return y,uv


def compare_loss(ff,packets,keys,intact):
    impaired=b''.join(packet for i,packet in enumerate(packets) if i!=LOST)
    n=len(packets)
    reference=None
    for decoder in CODECS:
        raw=decode(ff,decoder,impaired,n-1)
        if reference is None:
            reference=raw
        else:
            require(reference==raw,"loss decoder outputs differ")
    original=np.frombuffer(intact,np.uint8).reshape(n,STRIDE)
    received=np.frombuffer(reference,np.uint8).reshape(n-1,STRIDE)
    rows=[]
    for i in range(n):
        # No placeholder enters the decoder. Repeat picture 8 for display
        # at 9, and use the next actual decoded output at source position 10.
        j=i-int(i>=LOST)
        full=np.array_equal(original[i],received[j])
        y1,uv1=visible(original[i])
        y2,uv2=visible(received[j])
        change=np.abs(y1.astype(np.int16)-y2)
        count=int(np.count_nonzero(change))
        cropped=count==0 and np.array_equal(uv1,uv2)
        require(not full or cropped,"visible crop differs on a fully equal frame")
        if i<LOST:
            require(full,f"changed before removal at frame {i}")
        rows.append(dict(frame=i,displayed_frame=LOST-1 if i==LOST else i,key=int(i in keys),
                        full_match=int(full),visible_match=int(cropped),mae_y=round(float(change.mean()),8),
                        changed_y=count,hold=int(i==LOST),max_delta_y=int(change.max())))
    def stable(field):
        last=max((r["frame"] for r in rows[LOST+1:] if not r[field]),default=LOST)
        return last+1 if last+1<n else None
    recovered=stable("full_match")
    recovered_visible=stable("visible_match")
    subsequent=next((i for i in keys if i>LOST),None)
    if subsequent is not None:
        require(recovered is not None and recovered<=subsequent,
                "decoder disagreement persists after a later key")
    ticks=(n if recovered is None else recovered)-LOST
    summary=dict(loss_frame=LOST,lost_type="key" if LOST in keys else "inter",lost_bytes=len(packets[LOST]),
                 next_key=subsequent,next_key_ms=round((subsequent-LOST)*1000/RATE,6) if subsequent is not None else None,
                 recovery_frame=recovered,recovery_ms=round(ticks*1000/RATE,6) if recovered is not None else None,
                 censored=int(recovered is None),observed_ticks=ticks,observed_ms=round(ticks*1000/RATE,6),
                 changed_frames=sum(1-r["full_match"] for r in rows),
                 visible_changed_frames=sum(1-r["visible_match"] for r in rows),
                 visible_recovery_frame=recovered_visible,
                 post_loss_mae_y=round(mean(r["mae_y"] for r in rows[LOST+1:]),8),
                 held_mae_y=rows[LOST]["mae_y"],post_loss_peak_mae_y=max(r["mae_y"] for r in rows[LOST+1:]),
                 loss_obu_sha256=sha256(impaired).hexdigest(),loss_decoded_sha256=sha256(reference).hexdigest())
    return summary,rows


def process(base,ff,group,scene):
    cut=group in CUT
    n=90 if cut else 30
    keys=(CUT if cut else SCHEDULES)[group]
    directory=base/group/PROFILE/scene
    meta,rows,payload,packets,checks=inputs(directory,group,scene,keys,n)
    trace=header_trace(ff,payload)
    headers=check_trace(trace,packets,keys)
    for header,row in zip(headers,rows,strict=True):
        header.update(frame_id=row["frame_id"],last_check128=row["last_check128"])
    full=intact_decode(ff,payload,checks)
    restarts=seek_checks(ff,packets,keys,full)
    key_bytes=sum(len(packets[j]) for j in keys)
    result=dict(group=group,scene=scene,name=meta['name'],frames=n,
                key_indices=" ".join(map(str,keys)),keys=len(keys),inter=n-len(keys),
                restarts=len(restarts),restarted_pictures=sum(r["pictures"] for r in restarts),
                payload_bytes=len(payload),key_bytes=key_bytes,inter_bytes=len(payload)-key_bytes,
                max_key_bytes=max(len(packets[j]) for j in keys),
                max_inter_bytes=max((len(pkt) for j,pkt in enumerate(packets) if j not in keys),default=None))
    recovery=[]
    if not cut:
        summary,recovery=compare_loss(ff,packets,keys,full)
        result.update(summary)
    proof=dict(status="PASS",keys=keys,pictures=n,headers=len(headers),
               last_checked_bytes=n*CHECK_BYTES,restarts=restarts,
               decoded_sha256=sha256(full).hexdigest(),
               **{k:meta[k] for k in ("source","start","image","adapter","native_sha256","trace_sha256","obu_sha256")})
    if cut:
        proof.update(frame_sha256=[sha256(memoryview(full)[i*STRIDE:(i+1)*STRIDE]).hexdigest() for i in range(n)],
                     packet_sha256=[sha256(p).hexdigest() for p in packets],
                     key_bytes=[len(packets[i]) for i in keys])
    else:
        proof.update({k:result[k] for k in ("loss_obu_sha256","loss_decoded_sha256","recovery_frame","censored")})
    def label(data):
        return [dict(group=group,scene=scene,**r) for r in data]
    return result,proof,label(headers),label(recovery)


def summarize(rows):
    completed=[r for r in rows if not r["censored"]]
    frames=Counter(str(r["recovery_frame"]) if not r["censored"] else "censored" for r in rows)
    agg=dict(clips=len(rows),lost_type=rows[0]["lost_type"],next_key=rows[0]["next_key"],
             next_key_ms=rows[0]["next_key_ms"],recovered=len(completed),
             censored=len(rows)-len(completed),recovery_frames=dict(sorted(frames.items())),
             median_recovery_ms=median(r["recovery_ms"] for r in completed) if completed else None,
             mean_observed_ticks=mean(r["observed_ticks"] for r in rows),
             mean_post_loss_mae_y=round(mean(r["post_loss_mae_y"] for r in rows),8))
    for key in ("frames","keys","inter","restarts","restarted_pictures","visible_changed_frames",
                "changed_frames","payload_bytes","key_bytes","inter_bytes"):
        agg[key]=sum(r[key] for r in rows)
    return agg


def match_set(group,scene,proof,peer):
    for name in ("image","adapter","native_sha256","start","source"):
        require(proof[name]==peer[name],f"{group}/{scene} mismatched {name}")


def derive(items):
    groups={}
    for group in SCHEDULES:
        batch=[]
        for scene in FILES:
            result,proof,_,_=items[group,scene]
            match_set(group,scene,proof,items["boardD",scene][1])
            batch.append(result)
        groups[group]=summarize(batch)
    base=items["boardD-extended","01"][1]
    forced=items["boardD-cut","01"][1]
    match_set("boardD-cut","01",forced,base)
    require(base["start"]==405 and base["keys"]==[0,30,60] and forced["keys"]==[0,30,45,75],
            "cut key schedule")
    def counts(field,first,end):
        return sum(base[field][j]==forced[field][j] for j in range(first,end))
    cut=dict(status="PASS",scene="01",source_start=405,forced_key=45,source_frame=450,
             baseline_at_45="inter",requested_at_45="key",groups={g:items[g,"01"][1] for g in CUT},
             decoders=CODECS,equal_packets_before_cut=counts("packet_sha256",0,45),
             equal_pictures_before_cut=counts("frame_sha256",0,45),
             equal_packets_from_cut=counts("packet_sha256",45,90),
             equal_pictures_from_cut=counts("frame_sha256",45,90))
    summary=dict(status="PASS",profile=PROFILE,loss_frame=LOST,
                 comparison="Exact uncropped I420 against the intact decode of the same stream",
                 policy="Remove one whole picture. Hold 8 at 9. Resume decoding at 10.",
                 recovery="First tick from 10 with exact full coded equality through the end",
                 censoring="Unresolved by frame 29 gives 21 observed ticks and no recovery time",
                 group_scope="16 matched files per group. The recorded camera is separate.",
                 groups=groups,recorded_camera=items["boardD","cam"][0])
    return summary,cut


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-j","--jobs",type=int,default=2)
    parser.add_argument("--evidence",type=Path,default=ROOT/"evidence")
    parser.add_argument("--ffmpeg",type=Path,default=FF)
    args=parser.parse_args()
    require(args.ffmpeg.is_file() and args.jobs>0,"provide camera Python or --ffmpeg and positive jobs")
    jobs=[(g,s) for g in SCHEDULES for s in FILES+(["cam"] if g=="boardD" else [])]
    jobs.extend((g,"01") for g in CUT)
    for g,s in jobs:
        p=args.evidence/g/PROFILE/s
        require(all((p/file).is_file() for file in ("encode.json","stream.csv","stream.obu")),f"missing {p}")
    start=time.monotonic()
    items={}
    issues={}
    with ThreadPoolExecutor(max_workers=args.jobs) as workers:
        pending={workers.submit(process,args.evidence,args.ffmpeg,*job):job for job in jobs}
        for future in as_completed(pending):
            job=pending[future]
            try:
                items[job]=future.result()
                if len(items)%10==0:
                    print(f"Verified {len(items)} of {len(jobs)} streams",flush=True)
            except Exception as err:
                issues["/".join(job)]=str(err)
                print("FAIL",*job,err,flush=True)
    receipts={g:{s:items[g,s][1] for group,s in jobs if group==g and (g,s) in items} for g in [*SCHEDULES,*CUT]}
    proof=dict(status="FAIL" if issues else "PASS",decoders=CODECS,streams=len(items),
               issues=issues,reports=receipts,
               files={str(p.relative_to(ROOT)):filehash(p) for p in
                   (HERE/"verify.py",HERE/"inspect_av1.py",ROOT/"D/verify/check_last.py",ROOT/"review/last.py")},
               ffmpeg_sha256=filehash(args.ffmpeg),libcheck_sha256=filehash(LIB) if LIB.exists() else None,
               wall_s=round(time.monotonic()-start,3))
    if not issues:
        try:
            summary,cut=derive(items)
            selected=[items[g,s] for g,s in jobs if g in SCHEDULES]
            write_csv("clips.csv",[r[0] for r in selected])
            write_csv("recovery.csv",[row for r in selected for row in r[3]])
            write_csv("headers.csv",[row for job in jobs for row in items[job][2]])
            write_json("summary.json",summary)
            write_json("cut.json",cut)
            proof["totals"]=dict(pictures=sum(r[0]["frames"] for r in items.values()),
                       keyframes=sum(r[0]["keys"] for r in items.values()),
                       restarts=sum(r[0]["restarts"] for r in items.values()),
                       restarted_pictures=sum(r[0]["restarted_pictures"] for r in items.values()),
                       last_checked_bytes=sum(r[1]["last_checked_bytes"] for r in items.values()),
                       loss_trials=len(selected),loss_pictures=sum(r[0]["frames"]-1 for r in selected))
            proof["outputs"]={n:filehash(HERE/n) for n in ("clips.csv","recovery.csv","headers.csv","summary.json","cut.json")}
        except Exception as err:
            issues["cross_check"]=str(err)
            proof["status"]="FAIL"
    write_json("verification.json",proof)
    print(proof["status"],proof.get("totals",issues),proof["wall_s"],"s",flush=True)
    return int(bool(issues))


if __name__=="__main__":
    raise SystemExit(main())
