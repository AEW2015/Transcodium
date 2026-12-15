#!/usr/bin/env python3
"""Tabulate visible-picture quality and coefficient coder workload."""
import argparse
import csv
import json
import math
from pathlib import Path
from statistics import mean

HERE = Path(__file__).resolve().parent
BLOCKS = 120*68
CLOCKS_PER_SYMBOL = 4.3


def percentile(values, pc):
    return sorted(values)[max(0, math.ceil(pc*len(values))-1)]



def packet_size(frame, tile_bytes):
    frame_obu = tile_bytes + (16 if frame else 11)
    return (3 if frame else 16) + max(1,(frame_obu.bit_length()+6)//7) + frame_obu


def summarize(data):
    rows, scores = data["rows"], data["scores"]
    count = len(rows)
    y, uv, dead = data["policy"]
    avg, row_first = data.get("mean_uv", False), data.get("row_first", False)
    assert len(scores) == count and [r[0] for r in rows] == list(range(count))
    vmaf = [r["vmaf"] for r in scores]
    span = min(count, 30)
    window, start = min((mean(vmaf[i:i+span]),i) for i in range(count-span+1))
    # Offsets are in collect.c report(). Each plane aggregate contains
    # token, nonzero and nonempty counts followed by a histogram from 0.
    c = 6+y
    bins = c+4+uv
    assert all(len(r) == bins+33 and sum(r[5:c]) == BLOCKS and sum(r[c+3:bins]) == 2*BLOCKS
               and sum(r[bins:]) == BLOCKS for r in rows)
    total = list(map(sum, zip(*rows)))
    pixels = count*BLOCKS
    hist_y, hist_uv, hist_cost = total[5:c], total[c+3:bins], total[bins:]
    def avg_eob(histogram):
        return round(sum(i*n for i,n in enumerate(histogram))/sum(histogram),3)

    # One split per 64x64 and 32x32, PARTITION_NONE at each 16x16.
    # Four mode tokens on keyframes or eight on inter, counting that
    # PARTITION_NONE. Add a transform-type token per nonempty luma block.
    coeff = [r[2]+r[c] for r in rows]
    modes = [BLOCKS*(8 if r[0] else 4) + BLOCKS//16 + BLOCKS//4 + r[4] for r in rows]
    cycles = [round(750+max(47*BLOCKS,CLOCKS_PER_SYMBOL*(a+b))) for a,b in zip(coeff,modes)]
    packet = [packet_size(r[0], r[1]) for r in rows]
    tag = dict(clip=data["clip"], frames=count, y=y, uv=uv, dead=dead,
               uv_mode="mean" if avg else "transform", y_first="row" if row_first else "col")
    table = dict(**tag, vmaf=round(mean(vmaf),5), p05=round(percentile(vmaf,0.05),5),
                 minimum=round(min(vmaf),5), min_frame=vmaf.index(min(vmaf)),
                 worst_window=round(window,5), window_start=start, window_frames=span,
                 **{k:round(mean(r[k] for r in scores),3) for k in ["psnr_y","psnr_cb","psnr_cr"]},
                 peak_tile_bytes=max(r[1] for r in rows), peak_packet_bytes=max(packet),
                 peak_packet_frame=packet.index(max(packet)), mbps30=round(mean(packet)*8*30/1e6,4),
                 y_eob=avg_eob(hist_y), uv_eob=avg_eob(hist_uv),
                 y_nonzero=round(total[3]/pixels,3), uv_nonzero=round(total[c+1]/pixels/2,3),
                 peak_coeff_symbols=max(coeff), peak_total_symbols=max(a+b for a,b in zip(coeff,modes)),
                 key_est_cycles=cycles[0], mean_est_cycles=round(mean(cycles)),
                 p95_est_cycles=percentile(cycles,0.95), peak_est_cycles=max(cycles),
                 peak_cycle_frame=cycles.index(max(cycles)))
    histogram = dict(**tag, y_eob=hist_y, uv_eob=hist_uv, macroblock_symbols=hist_cost)
    return table, histogram


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--runs", type=Path, default=HERE/".runs")
    p.add_argument("--out", type=Path, default=HERE)
    args = p.parse_args()
    items = [summarize(json.loads(path.read_text())) for path in args.runs.glob("*.json")]
    if not items:
        p.error("Run sweep.py first")
    items.sort(key=lambda pair: tuple(list(pair[0].values())[:7]))
    args.out.mkdir(exist_ok=True)
    with (args.out/"quality.csv").open("w") as out, (args.out/"histograms.jsonl").open("w") as hist:
        writer = csv.DictWriter(out, fieldnames=items[0][0].keys(), lineterminator="\n")
        writer.writeheader()
        for table, histogram in items:
            writer.writerow(table)
            hist.write(json.dumps(histogram, separators=(",",":"))+"\n")
    with (args.out/"sources.sha256").open("w") as out:
        for clip in sorted({table["clip"] for table,_ in items}):
            digest = (args.runs/(clip+".sha256")).read_text().strip()
            out.write(digest+"  "+clip+"\n")


if __name__ == "__main__":
    main()
