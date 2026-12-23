#!/usr/bin/env python3
"""Cross-check camera and replay receipts from bytes and integer thirds of a nanosecond.

Use the 30 Hz source timeline for replays and actual dequeue timestamps for
validated camera frames, including any skipped by the encoder.
No score generation, decoding, simulations or device access.
"""
import argparse
from collections import Counter
from hashlib import sha256
from pathlib import Path
from statistics import mean
import csv
import json
import math

HERE=Path(__file__).resolve().parents[2]/"review"
EVIDENCE=HERE.parent/"evidence"
TICK=100_000_000
MS=3_000_000
WIRE=30_000  # 10 us per byte at 800 kb/s
BUDGETS={"d33":TICK,"d50":50*MS,"d67":2*TICK}


def check(condition, description):
    if not condition:
        raise ValueError(description)


def close(x, y):
    return math.isclose(x,y,abs_tol=1e-7,rel_tol=1e-10)


def one(directory, identities):
    load=lambda name: json.loads((directory/name).read_text())
    trace,score,meta=map(load,["scores.json","score.json","encode.json"])
    live=meta.get("live",False)
    scene=meta['scene']
    n,r=meta["timeline"],meta["fps"]
    with (directory/"stream.csv").open() as f:
        rows=list(csv.DictReader(f))
    if live:
        camera=meta["capture"]
        raw=camera["raw"]
        zero=raw[0]["dequeue_ns"]
        origins=[3*(f["dequeue_ns"]-zero) for f in raw]
        ids={f["frame_id"]:k for k,f in enumerate(raw)}
        check(len(ids)==n==len(raw)==camera["frames"],"live frame IDs")
        check(all(a<b for a,b in zip(origins,origins[1:])),"live source timestamps")
        check(all(a<b for a,b in zip(ids,list(ids)[1:])),"live camera ID order")
        check(raw[-1]["frame_id"]-raw[0]["frame_id"]+1-n==camera["source_gaps"],"live source gaps")
        selected=[ids[int(row["camera_id"])] for row in rows]
        check(sorted(set(selected))==selected,"live selected order")
        check(n-len(selected)==camera["encode_skips"]==score["encode_skips"],"live encode skips")
        check(all(int(row["start_ns"])==raw[i]["dequeue_ns"] and int(row["camera_ticks"])==raw[i]["ticks"]
                  for row,i in zip(rows,selected)),"live selected timestamps")
        done=[int(row["done_ns"]) for row in rows]
        check(all(a<b for a,b in zip(done,done[1:])),"live completion timestamps")
        seconds=(done[-1]-zero)/1e9
        check(close(seconds,meta["wall_s"]) and close(len(rows)/seconds,score["encoded_fps"]),"live duration")
    else:
        origins=[k*TICK for k in range(n)]
        selected=[j*30//r for j in range(n*r//30)]
        seconds=n/30
    check(selected==meta["source_frames"]==trace["selected"],"source frame IDs")
    check(n==score["frames"] and (0 if live else n-len(selected))==score["planned_skips"],"frame counts")
    check(len(selected)==score["coded"]==score["decoded"] and score["decoder_drops"]==0,"decoded count")
    payload=(directory/"stream.obu").read_bytes()
    csv_hash=sha256((directory/"stream.csv").read_bytes()).hexdigest()
    check(csv_hash==meta["trace_sha256"],"CSV digest")
    check(sha256(payload).hexdigest()==meta["obu_sha256"]==score["stream_sha256"],"payload digest")
    check(len(rows)==len(selected) and [int(row["frame"]) for row in rows]==list(range(len(rows))),"trace rows")
    sizes=[int(row["bytes"]) for row in rows]
    check(sizes==trace["bytes"] and sum(sizes)==len(payload),"byte counts")
    check(close(len(payload)*.008/seconds,score["kbps"]),"bitrate")
    check(score["over_picture"]==sum(s*r>100000 for s in sizes),"picture overages")
    if live:
        windows=[sum(s for u,s in zip(done,sizes) if t-10**9<u<=t) for t in done]
    else:
        windows=[sum(s for i,s in zip(selected,sizes) if k-29<=i<=k) for k in range(29,n)]
    check(score["window_fail"]==sum(z>100000 for z in windows),"window overages")
    check((not windows and score["peak_kbps"] is None) or close(max(windows)*.008,score["peak_kbps"]),"peak bitrate")
    signature=(scene,meta["start"],n,str(directory) if live else None)
    check(identities.setdefault(signature,score["src_sha256"])==score["src_sha256"],"different source for same window")
    signature+=(meta["height"],r)
    check(identities.setdefault(signature,meta["native_sha256"])==meta["native_sha256"],"different native input")
    same=True
    if meta.get("same_as_core") is not None and "cycles" not in rows[0]:
        comparison=EVIDENCE/("extended" if n==90 else "sim" if r==30 else "alt")/directory.parent.name/scene/"stream.obu"
        same=payload==comparison.read_bytes()
        check(same==meta["same_as_core"],"reported core identity differs from direct comparison")
    e=l=offset=0
    arrivals=[]
    for j,(tick,z,row) in enumerate(zip(selected,sizes,rows)):
        check(payload[offset:offset+2]==b"\x12\x00","temporal delimiter")
        offset+=z
        if "sim_wall_s" in meta:
            dt=round(float(row["ready_ms"])*MS)
        elif "cycles" in row:
            dt=int(row["cycles"])*36
        else:
            dt=(int(row["done_ns"])-int(row["start_ns"]))*3
            check(int(row["start_ns"])<=int(row["ioctl_start_ns"])<int(row["ioctl_end_ns"])<=int(row["done_ns"]),"board timestamp order")
            check(int(row["requests"])==(1 if meta["arch"] in ("A","E","F","G","H","J","K") else {360:1,480:1,540:2,720:2,1080:5}[meta["height"]]),"session count")
        e=3*(done[j]-zero) if live else max(e,origins[tick])+dt
        l=max(l,e)+WIRE*z
        arrivals.append((tick,l))
        for name,value in (("service_ms",dt),("packet_ms",e),("arrival_ms",l),("delay_ms",l-origins[tick])):
            check(close(trace[name][j],value/MS),name)
    held=[max((i for i in selected if i<=k),default=-1) for k in range(n)]
    check(trace["held_source"]==held,"undelayed presentation IDs")
    for tag,b in BUDGETS.items():
        shown=[max((i for i,t in arrivals if i<=k and t<=origins[k]+b), default=-1) for k in range(n)]
        check(shown==trace[tag+"_source"],tag+" presentation IDs")
        totals=dict(late=sum(t>origins[i]+b for i,t in arrivals),blank=shown.count(-1),
                    unused=len(rows)-len(set(shown)-{-1}),fresh=sum(i==k for k,i in enumerate(shown)),
                    repeats=sum(i==j>=0 for i,j in zip(shown,shown[1:])))
        for k,v in totals.items():
            check(score[tag+"_"+k]==v,tag+" "+k)
    for metric in ["vmaf","ssim"]:
        for tag in ["held","d50"]:
            key=tag+"_"+metric
            check(len(trace[key])==n and close(mean(trace[key]),score[key]),key)
            if tag=="d50":
                check(all(x==0 for i,x in zip(trace["d50_source"],trace[key]) if i==-1),key+" blank penalty")
        check(close(mean(trace["held_"+metric][i] for i in selected),score["selected_"+metric]),metric+" selected")
    for metric,match,den in [("tracking","track_match","track_ref"),("object_recall","object_match","object_ref"),
                             ("object_precision","object_match","object_pred"),("text_recall","word_match","word_ref")]:
        check(0<=score[match]<=score[den],metric+" counts")
        check(close(score[metric],score[match]/score[den]) if score[den] else score[metric] is None,metric+" denominator")
    return dict(verified=1,differing_payloads=int(not same),source_ticks=n,pictures=len(rows),bytes=len(payload),over_picture=score["over_picture"],
                over_1s_window=score["window_fail"],d50_late=score["d50_late"],d50_unused=score["d50_unused"])


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('groups',nargs='+')
    a=p.parse_args()
    issues={}
    result={"scope":"replay and capture receipt checks, no independent decode or vision inference",
            "check_sha256":sha256(Path(__file__).read_bytes()).hexdigest(),"groups":{},"issues":issues}
    identities={}
    for group in a.groups:
        folders=sorted((EVIDENCE/group).glob("*/*/encode.json"))
        scores=Counter()
        for path in folders:
            if not path.with_name("score.json").is_file():
                scores["unscored"]+=1
                continue
            try:
                scores.update(one(path.parent,identities))
            except (ValueError,KeyError,IndexError,OSError,TypeError) as err:
                issues[str(path.parent.relative_to(EVIDENCE))]=str(err)
        if not folders:
            issues[group]="missing group"
        result["groups"][group]=dict(encodes=len(folders),**scores)
    print(json.dumps(result,indent=2))
    return int(bool(issues))


if __name__=="__main__":
    raise SystemExit(main())
