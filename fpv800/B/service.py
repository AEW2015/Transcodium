"""Resolve board time into disjoint stages, then replay the 800 kb/s link.

The primary table uses 30 fps file input and independent camera sessions.
No hardware access. Input hashes and all frame timestamps are checked.
"""
import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
from statistics import mean
import sys

BASE = Path(__file__).resolve().parent.parent / "evidence"
LINES = (360, 480, 540, 720, 1080)
STAGES = ("to_first_ioctl", "dma", "ioctl_other", "after_ioctl",
          "service", "encoder_queue", "link_queue", "payload", "total")


def require(condition, why):
    if not condition:
        raise ValueError(why)


def percentile(values, p):
    values = sorted(values)
    x = (len(values)-1)*p/100
    k = int(x)
    return values[k] + (x-k)*(values[min(k+1, len(values)-1)]-values[k])


def trace(folder, arch, height, live):
    desc = json.loads((folder / "encode.json").read_text())
    require((desc["arch"], desc["height"], desc["fps"], desc["live"]) ==
            (arch, height, 30, live), f"Profile mismatch {folder}")
    ticks = desc["source_frames"]
    path = folder / "stream.csv"
    require(sha256(path.read_bytes()).hexdigest() == desc["trace_sha256"], path)
    with path.open() as f:
        rows = list(csv.DictReader(f))
    require(len(rows) == len(ticks) > 0, path)
    if live:
        captured = desc["capture"]["raw"]
        t0 = captured[0]["dequeue_ns"]
        require(len(captured) == desc["timeline"] ==
                len(ticks)+desc["capture"]["encode_skips"], path)
    else:
        require(ticks == list(range(30)), path)
    results = []
    for j,(tick,r) in enumerate(zip(ticks,rows,strict=True)):
        start,first,last,done = (int(r[k]) for k in
                                  ("start_ns","ioctl_start_ns","ioctl_end_ns","done_ns"))
        if live:
            require(captured[tick]["dequeue_ns"] == start, path)
            require(captured[tick]["frame_id"] == int(r["camera_id"]), path)
            origin = (start-t0)/1e6
        else:
            origin = tick*1000/30
        req = 1 if arch == "A" else (1,1,2,2,5)[LINES.index(height)]
        require(int(r["requests"]) == req and int(r["frame"]) == j, path)
        dma = float(r["dma_ms"])
        service = (done-start)/1e6
        require(start <= first <= last <= done and 0 < dma <= (last-first)/1e6, path)
        require(abs(float(r["ready_ms"])-service) < 1e-8, path)
        results.append(dict(to_first_ioctl=(first-start)/1e6, dma=dma,
                            ioctl_other=(last-first)/1e6-dma, after_ioctl=(done-last)/1e6,
                            payload=int(r["bytes"])*.01, service=service,
                            sessions=req, origin=origin))
    # Each clip starts with empty encoder and link queues. The measured live
    # service already spans dequeue through packet readiness, including queuing.
    for saving, field in ((0,"total"),(1,"one_ms"),(2,"two_ms"),(float("inf"),"dma_only")):
        enc_end = link_end = 0.
        for r in results:
            origin = r["origin"]
            enc_start = origin if live else max(enc_end, origin)
            enc_end = enc_start + max(r["dma"], r["service"]-saving)
            link_start = max(enc_end,link_end)
            link_end = link_start + r["payload"]
            r[field] = link_end-origin
            if not saving:
                r["encoder_queue"] = enc_start-origin
                r["link_queue"] = link_start-enc_end
                subtotal = sum(r[k] for k in STAGES if k not in ("total","service"))
                require(abs(subtotal-r[field]) < 1e-8, path)
    score = folder/"score.json"
    if score.is_file():
        ref = json.loads(score.read_text())
        require(sum(r["total"] > 50 for r in results) == ref["d50_late"], score)
        require(abs(percentile([r["total"] for r in results],95)-ref["delay_p95"]) < 1e-6, score)
    return results, desc["timeline"]


def profile(base, arch, height, live):
    group = "board-live" if live else "board"
    names = ["cam"] if live else [f"{i:02d}" for i in range(1,17)]
    batch = [trace(base/group/f"{arch}-{height}p30"/name,arch,height,live) for name in names]
    rows = [r for data,_ in batch for r in data]
    out = dict(group=group, arch=arch, height=height, clips=len(batch),
               source_ticks=sum(n for _,n in batch), coded=len(rows),
               sessions_per_frame=rows[0]["sessions"])
    for name in STAGES:
        values = [r[name] for r in rows]
        out[name+"_mean_ms"] = round(mean(values),6)
        out[name+"_p95_ms"] = round(percentile(values,95),6)
    # Disjoint counts from adding the measured host interval and then the
    # reconstructed queues to each picture's DMA and serialized payload.
    out["late_50ms"] = sum(r["total"] > 50 for r in rows)
    out["late_dma_payload"] = sum(r["dma"]+r["payload"] > 50 for r in rows)
    direct = sum(r["service"]+r["payload"] > 50 for r in rows)
    out["late_added_host"] = direct - out["late_dma_payload"]
    out["late_added_queues"] = out["late_50ms"] - direct
    require(min(out["late_added_host"],out["late_added_queues"]) >= 0, out)
    for case,label in (("one_ms","save_1ms"),("two_ms","save_2ms"),("dma_only","dma_only")):
        out["late_if_"+label] = sum(r[case] > 50 for r in rows)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--arch", choices=("A","B","AB"), default="AB")
    ap.add_argument("--evidence", type=Path, default=BASE)
    args = ap.parse_args()
    rows = [profile(args.evidence,a,h,live) for live in (False,True)
            for h in LINES for a in args.arch]
    table = csv.DictWriter(sys.stdout, fieldnames=list(rows[0]))
    table.writeheader()
    table.writerows(rows)


if __name__ == "__main__":
    main()
