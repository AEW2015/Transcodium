#!/usr/bin/env python3
"""Replay three separate whole-picture losses in the 16 measured 90-picture D streams.

Run from fpv800 on Linux using the experiment's Python with its adjacent FFmpeg.
    PY="$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python"
    "$PY" -B D/bench/extended_loss.py

For each loss at zero-based tick t, remove its delimiter, sequence header if any,
and frame OBU. Feed the 89 remaining packets, in order, to fresh decoders.
Display the predecessor at t without inserting anything into either decoder.
From t+1 use the next available picture. Compare the damaged decode to the
unmodified decode of this same 90-tick recording. Recovery is the first tick
strictly after t from which every remaining tick through 89 matches exactly.
Report this for the whole 896x512 coded I420 and separately for the top-left
854x480 I420, all Y/U/V samples. Observed duration includes the held tick even
if the pixels happen to agree. An unresolved trial is right censored at tick
90, and has an empty recovery field. Time is on the 30 Hz display clock.

The two decoders run sequentially, reading packets from memory and emitting
one raw picture at a time. Retain only one scene and one damaged variant.
The CSV gives all 48 trials. The JSON adds aggregates, mismatch indices, and
bitstream and decoder digests. Only C/results/extended-loss.{csv,json} change.
This is an offline receiver simulation, with neither radio nor repair feedback.
"""
from collections import Counter
import csv
from hashlib import sha256
import json
import os
from pathlib import Path
import resource
from statistics import mean, median
import subprocess
import sys

for name in ("OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "OMP_NUM_THREADS"):
    os.environ[name] = "1"
if __name__ == "__main__":
    os.sched_setaffinity(0, {max(os.sched_getaffinity(0))})

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/"D/keys"))
import numpy as np
from inspect_av1 import (CODECS, FF, STRIDE, RATE, filehash, require, check_trace, header_trace)
from verify import inputs, visible

OUT = ROOT/"C/results"
GROUP = "boardD-extended"
PROFILE = "D-480p30"
N = 90
KEYS = [0,30,60]
LOSSES = (9,29,30)


def decode_pair(payload, count):
    """Require byte agreement for every coded YUV sample, including padding."""
    stored = []
    digest = sha256()
    for k, codec in enumerate(CODECS):
        cmd = [str(FF), "-nostdin", "-hide_banner", "-v", "error", "-xerror",
               "-threads", "1", "-filter_threads", "1", "-c:v", codec,
               "-f", "obu", "-i", "pipe:0", "-map", "0:v:0",
               "-fps_mode", "passthrough", "-pix_fmt", "yuv420p",
               "-threads", "1", "-f", "rawvideo", "pipe:1"]
        with os.fdopen(os.memfd_create("obu"), "w+b") as source, \
             os.fdopen(os.memfd_create("diagnostic"), "w+b") as diag:
            source.write(payload)
            source.seek(0)
            with subprocess.Popen(cmd, stdin=source, stdout=subprocess.PIPE, stderr=diag) as child:
                for i in range(count):
                    raw = child.stdout.read(STRIDE)
                    require(len(raw)==STRIDE, f"{codec} truncated picture {i}")
                    if k==0:
                        stored.append(raw)
                        digest.update(raw)
                    else:
                        require(raw==stored[i], f"{codec} disagreement at decoded picture {i}")
                require(not child.stdout.read(1), f"{codec} excess decoded bytes")
                status = child.wait(timeout=30)
                diag.seek(0)
                error = diag.read(2048)
                require(status==0 and not error, f"{codec} exit {status} {error!r}")
    return stored, digest.hexdigest()


def ms(ticks):
    return round(ticks*1000/RATE,6)


def recovery(changed, loss, prefix):
    # Current-tick concealment, even if identical, costs one tick.
    first = max([loss, *changed])+1
    end = first if first<N else None
    ticks = first-loss
    fields = dict(recovery_frame=end, recovery_ms=ms(ticks) if end is not None else None,
                  observed_ticks=ticks, observed_ms=ms(ticks),
                  censored=int(end is None), changed_frames=len(changed))
    return {prefix+name:value for name,value in fields.items()}


def replay(meta, packets, intact, intact_digest, lost):
    payload = b"".join(packets[:lost]+packets[lost+1:])
    survived, digest = decode_pair(payload, N-1)
    full, crop, mae = [], [], []
    for i, original in enumerate(intact):
        actual = survived[i-int(i>=lost)]
        if actual==original:
            mae.append(0.)
            continue
        require(i>=lost, f"changed at {i} before loss {lost}")
        full.append(i)
        y1, uv1 = visible(np.frombuffer(original,np.uint8))
        y2, uv2 = visible(np.frombuffer(actual,np.uint8))
        delta = np.abs(np.subtract(y1,y2,dtype=np.int16))
        mae.append(float(delta.mean()))
        if delta.any() or not np.array_equal(uv1,uv2):
            crop.append(i)
    key = next(t for t in KEYS if t>lost)
    row = dict(scene=meta["scene"],name=meta["name"],start=meta["start"],loss_frame=lost,
               lost_type="key" if lost in KEYS else "inter",lost_bytes=len(packets[lost]),
               held_frame=lost-1,next_key=key,next_key_ms=ms(key-lost),
               **recovery(full,lost,""),**recovery(crop,lost,"visible_"),
               held_mae_y=round(mae[lost],8),post_loss_mae_y=round(mean(mae[lost+1:]),8),
               post_loss_peak_mae_y=round(max(mae[lost+1:]),8),
               full_match_at_30=int(30 not in full),visible_match_at_30=int(30 not in crop),
               full_match_at_60=int(60 not in full),visible_match_at_60=int(60 not in crop))
    row["loss_source_frame"] = meta["start"]+lost
    for prefix in ("","visible_"):
        recovered = row[prefix+"recovery_frame"]
        row[prefix+"recovery_source_frame"] = meta["start"]+recovered if recovered is not None else None
    proof = dict(**row,full_mismatch_ticks=full,visible_mismatch_ticks=crop,
                 obu_sha256=meta["obu_sha256"],trace_sha256=meta["trace_sha256"],
                 decoded_sha256=intact_digest,loss_obu_sha256=sha256(payload).hexdigest(),
                 loss_decoded_sha256=digest)
    return row, proof


def summarize(batch):
    out = dict(clips=len(batch),lost_type=batch[0]["lost_type"],next_key=batch[0]["next_key"])
    for prefix in ("","visible_"):
        frames = [r[prefix+"recovery_frame"] for r in batch]
        times = [r[prefix+"recovery_ms"] for r in batch if not r[prefix+"censored"]]
        ticks = [r[prefix+"observed_ticks"] for r in batch]
        counts = Counter("censored" if f is None else str(f) for f in frames)
        summary = dict(recovery_frames=dict(sorted(counts.items())),recovered=len(times),
                       censored=len(batch)-len(times),median_recovery_ms=median(times) if times else None,
                       min_observed_ticks=min(ticks),max_observed_ticks=max(ticks),
                       min_observed_ms=ms(min(ticks)),max_observed_ms=ms(max(ticks)),
                       mean_observed_ticks=round(mean(ticks),6),
                       changed_frames=sum(r[prefix+"changed_frames"] for r in batch),
                       recovered_by_next_key=sum(f is not None and f<=out["next_key"] for f in frames))
        out.update({prefix+k:v for k,v in summary.items()})
    return out


def scene(index):
    path = ROOT/"evidence"/GROUP/PROFILE/index
    meta,_,payload,packets,_ = inputs(path,GROUP,index,KEYS,N)
    check_trace(header_trace(FF,payload),packets,KEYS)
    intact, digest = decode_pair(payload,N)
    trials = [replay(meta,packets,intact,digest,t) for t in LOSSES]
    return meta["image"],trials


def main():
    require(FF.is_file() and len(CODECS)==2,"use the experiment Python with both AV1 decoders")
    images, rows, trials = set(), [], []
    for number in range(1,17):
        index = f"{number:02d}"
        image, results = scene(index)
        images.add(image)
        for row, proof in results:
            rows.append(row)
            trials.append(proof)
        print(index,[(r["loss_frame"],r["recovery_frame"],r["visible_recovery_frame"])
                     for r,_ in results],flush=True)
    require(len(images)==1 and len(rows)==48, "wrong image count or trial count")
    summary = {str(t):summarize([r for r in rows if r["loss_frame"]==t]) for t in LOSSES}
    report = dict(status="PASS",group=GROUP,profile=PROFILE,source_start=405,pictures=N,fps=RATE,
                  clips=16,trial_count=len(rows),keys=KEYS,decoders=CODECS,image=images.pop(),
                  threads_per_decoder=1,pictures_per_decoder=16*(N+len(LOSSES)*(N-1)),
                  coded="896x512 I420",visible="854x480 top-left I420",
                  policy="Independent packet removal. Display t-1 at t. Resume decoded pictures at t+1.",
                  recovery="First tick after loss matching every picture through 89. Censor at 90.",
                  checked="Packet hashes, per-picture request IDs, AV1 headers, byte agreement of both full decodes",
                  ffmpeg_sha256=filehash(FF),
                  source_sha256={str(p.relative_to(ROOT)):filehash(p) for p in
                                 (Path(__file__).resolve(),ROOT/"D/keys/verify.py",ROOT/"D/keys/inspect_av1.py")},
                  python_peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                  child_peak_rss_kib=resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
                  losses=summary,trials=trials)
    csv_path=OUT/"extended-loss.csv"
    with csv_path.open("w",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    report["csv_sha256"]=filehash(csv_path)
    (OUT/"extended-loss.json").write_text(json.dumps(report,indent=2,allow_nan=False)+"\n")
    print("PASS",json.dumps(summary),flush=True)


if __name__=="__main__":
    main()
