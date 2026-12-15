#!/usr/bin/env python3
"""Compare scan truncation and optional AC dead zones with native libaom."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]/"fastworker"))
import quality as q
from oracle import transform
sys.path.insert(0, str(HERE.parents[2]/"fixtures"))
from check import read_i420

POLICIES = ["21,1", "28,6", "10,1", "15,1", "28,1", "36,1", "256,1", "256,64"]


def modify(src):
    def patch(old, new):
        nonlocal src
        if src.count(old) != 1:
            raise ValueError(f"Unsupported reference code at {old}")
        src = src.replace(old, new)

    heading = "static void reconstruct_block("
    patch(heading, (HERE/"collect.c").read_text()+"\n"+heading)
    src = transform(src, "ycap", "ccap", "dead", "avg", "row_first")
    init = "    const int full_picture = picture_height > HEIGHT;"
    patch(init, init+"""
    avg = atoi(getenv("AVG")); row_first = atoi(getenv("ROW_FIRST"));
    ycap = atoi(getenv("CAP_Y")); ccap = atoi(getenv("CAP_C")); dead = atoi(getenv("DEAD"));
    if (*getenv("DUMP")) {
        dump = fopen(getenv("DUMP"), "w");
        require(dump != NULL, "Cannot open sample file");
    }""")
    start = "    const int superblock_columns = tile_width / 64;"
    patch(start, start+"""
    Counts stats[2] = {0};
    int costs[33] = {0};""")
    mode = "        fixed_block_modes(&range, cdf, x - origin, y, frame != 0);"
    patch(mode, mode+"""
        int group_symbols = 0;""")
    patch("            coeff_tokens(&symbols, levels, n, 0);", """
            int tokens = coeff_tokens(&symbols, levels, n, 0);
            count_block(&stats[plane != 0], levels, n, tokens, frame, i);
            group_symbols += tokens;
            if (plane == 2) costs[group_symbols >= 256 ? 32 : group_symbols/8]++;""")
    mark = '    printf("AV1_FIXED_TILE_ORACLE'
    patch(mark, "    report(frame, length, stats, costs);\n"+mark)
    patch('        require(fwrite(source, 1, crop_samples, recon_out) == crop_samples, "Short reconstruction write");', """
        for (int p = 0; p < 3; p++) {
            const size_t start = p ? crop_luma + (p-1)*crop_luma/4 : 0;
            const size_t size = p ? Y_SAMPLES/4 : Y_SAMPLES;
            require(fwrite(source+start, 1, size, recon_out) == size, "Short visible reconstruction");
        }""")
    return src


def run(task):
    tmp, clip, count, policy, vmaf_threads, samples, save, row_first, avg = task
    y, uv, dead = policy
    name = f"{clip}-y{y}-uv{uv}-d{dead}"
    if row_first:
        name += "-row"
    if avg:
        name += "-mean"
    dump = str((save / (name + ".txt")).resolve()) if samples else ""
    env = dict(os.environ, CAP_Y=str(y), CAP_C=str(uv), DEAD=str(dead), DUMP=dump,
               ROW_FIRST=str(int(row_first)), AVG=str(int(avg)))
    source = tmp/(clip+".yuv")
    with TemporaryDirectory(dir=tmp) as wd:
        work = Path(wd)
        result = subprocess.run([tmp/"sweep","80","--fixed-tile",work,source,"1088",str(count)],
                                env=env, check=True, capture_output=True, text=True)
        rows = [list(map(int, line.split()[1:])) for line in result.stdout.splitlines()
                if line.startswith("TRACE ")]
        assert len(rows) == count and [row[0] for row in rows] == list(range(count))
        rec = work/"tile-recon.i420"
        assert rec.stat().st_size == source.stat().st_size
        subprocess.run([q.HOST["find_vmaf"](), "-q", "-r", source, "-d", rec, "-w", "1920",
                        "-h", "1080", "-p", "420", "-b", "8", "--threads", str(vmaf_threads),
                        "--json", "--feature", "psnr", "--model", "version=vmaf_v0.6.1",
                        "-o", work/"metrics.json"], check=True)
        metrics = json.loads((work/"metrics.json").read_text())
        assert len(metrics["frames"]) == count
        scores = [{k: v for k, v in m["metrics"].items() if k == "vmaf" or k.startswith("psnr")}
                  for m in metrics["frames"]]
        payload = dict(policy=policy, clip=clip, rows=rows, scores=scores, row_first=row_first, mean_uv=avg)
        (save/(name+".json")).write_text(json.dumps(payload, separators=(",",":")))
        print(name, "mean %.2f min %.2f bytes %d peak Y/UV syms %d/%d" %
              (sum(f["vmaf"] for f in scores)/count, min(f["vmaf"] for f in scores),
               max(r[1] for r in rows), max(r[2] for r in rows), max(r[6+y] for r in rows)), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clips", nargs="+", required=True, metavar="NAME=PATH")
    parser.add_argument("--policies", nargs="+", default=POLICIES)
    parser.add_argument("--jobs", type=int, default=6)
    parser.add_argument("--threads", type=int, default=1)
    parser.add_argument("--frames", type=int)
    parser.add_argument("--samples", action="store_true", help="Dump coefficient traces into --save")
    parser.add_argument("--mean-uv", action="store_true",
                        help="Chroma DC from nearest integer mean residual")
    parser.add_argument("--row-first", action="store_true",
                        help="Transpose residual and coefficients for Y only around forward DCT")
    parser.add_argument("--both-orders", action="store_true", help="Run both orders of Y transform")
    parser.add_argument("--save", type=Path, default=HERE/".runs")
    args = parser.parse_args()
    if args.jobs < 1 or args.threads < 1 or (args.frames is not None and args.frames < 1):
        parser.error("Jobs, threads and frame limit must be positive")
    args.save.mkdir(exist_ok=True, parents=True)
    policies = []
    for policy in args.policies:
        fields = list(map(int, policy.split(",")))
        y, uv, dead = fields if len(fields) == 3 else fields+[0]
        assert 1 <= y <= 256 and 1 <= uv <= 64 and dead >= 0
        if args.mean_uv and uv != 1:
            parser.error("--mean-uv needs UV=1")
        policies.append((y, uv, dead))
    with TemporaryDirectory(dir=HERE) as path:
        tmp = Path(path)
        q.build(tmp, modify)
        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            jobs = []
            for spec in args.clips:
                clip, _, source = spec.partition("=")
                if not clip.replace("_", "").isalnum() or not source:
                    parser.error("Provide clips as NAME=PATH using letters, digits and underscores")
                raw = Path(source)
                total, rest = divmod(raw.stat().st_size, 3133440)
                assert not rest and total
                count = min(total, args.frames or total)
                sha = read_i420(raw,total)
                manifest = raw.parent/"reference-manifest.json"
                if manifest.exists():
                    assert sha == json.loads(manifest.read_text())["reference_sha256"]
                (args.save/(clip+".sha256")).write_text(sha+"\n")
                q.HOST["crop_i420"](raw,tmp/(clip+".yuv"),1920,1080,1920,1088,count)
                for policy in policies:
                    for row_first in ([False,True] if args.both_orders else [args.row_first]):
                        jobs.append(pool.submit(run, (tmp, clip, count, policy, args.threads,
                                                      args.samples, args.save, row_first, args.mean_uv)))
            for job in jobs:
                job.result()


if __name__ == "__main__":
    main()
