#!/usr/bin/env python3
"""Decode H/K board motion fields and compare with matched on-chip captures.

Run the notebook Python from fpv800 after all sessions finish.
    python -B E/bench/mv/lpddr.py --name lpddr evidence/board{H,K}*
    python -B E/bench/mv/lpddr.py --dry-run boardK/K-480p30/01

Output is a NEW folder E/bench/mv/results/NAME. The existing on-chip archives
remain read-only. Pass --expect N for the required number of scene receipts.
Live captures are different camera intervals and cannot be paired. There are
no matching on-chip 720p or 1080p reference captures. Reports include these
streams independently, without imputing a zero displacement difference.
"""
import argparse
from collections import Counter, defaultdict
from functools import lru_cache
import re
import mi
from mi import (EVIDENCE, HERE, LIB_SHA, PATH, ROOT, VECTORS, csv, digest,
                filehash, json, library, np, require)
from extract import LAST, NEW, SKIP, extract, scenes

RESULTS = HERE/"results"
DIRECTIONS = ("zero", "left", "right", "up", "down", "up_left", "up_right", "down_left", "down_right")
PAIR_FIELDS = ("scene", "width", "height", "fps", "source", "start", "timeline",
               "source_frames", "native_sha256", "keys", "gain_code", "live", "period", "auto_cut")
BATCHES = {
    "boardE": "baseline", "boardF": "baseline", "boardJ": "baseline",
    "boardE-full": "e30", "boardF-full": "f30", "boardJ-full": "j30",
    "boardF-tuned-full": "f9", "boardF-mv9": "finalists",
    "boardE-retest-full": "e90", "boardF-refresh-full": "f90", "boardJ-retest-full": "j90",
}
CACHED = {}


def control(group, meta):
    """Select by architecture and experiment only, before inspecting results."""
    arch, h, scene = meta["arch"], meta["height"], meta["scene"]
    if meta["live"]:
        return None, "separate live interval"
    if h > 540:
        return None, "no on-chip profile"
    other = "F" if arch == "H" else ("J" if h == 540 else "E")
    suffix = group[6:]
    if arch == "K" and suffix == "-refresh-full":
        suffix = "-retest-full"
    group = "board"+other+suffix
    return EVIDENCE/group/f"{other}-{h}p30"/scene, "paired"


@lru_cache(maxsize=None)
def cached_batch(batch):
    folder = RESULTS/batch
    path = folder/"manifest.json"
    proof = json.loads(path.read_text())
    require(proof["status"] == "PASS" and proof["decoder_sha256"] == LIB_SHA, f"{batch} decoder")
    for script, expected in proof["scripts"].items():
        require(filehash(HERE/script) == expected, f"{batch} stale script {script}")
    require(proof["csv_sha256"]["scenes.csv"] == filehash(folder/"scenes.csv"), f"{batch} stale index")
    with (folder/"scenes.csv").open() as stream:
        index = {(r["group"], int(r["height"]), r["scene"]): r for r in csv.DictReader(stream)}
    require(len(index) == proof["scenes"], f"{batch} duplicate or missing indices")
    CACHED[batch] = filehash(path)
    return index


def baseline(lib, folder, meta):
    group = folder.parent.parent.name
    if group not in BATCHES:
        return extract(lib, folder)[2]
    batch = BATCHES[group]
    row = cached_batch(batch)[group, meta["height"], meta["scene"]]
    for k in ("image", "obu_sha256", "trace_sha256", "arch"):
        require(row[k] == meta[k], f"on-chip {k} mismatch at {folder}")
    path = RESULTS/batch/row["raster"]
    require(path.resolve().parent == RESULTS/batch, "unexpected cached raster path")
    with np.load(path, allow_pickle=False) as data:
        grid = data["codes"]
    require(grid.dtype == np.uint8 and digest(grid) == row["raster_sha256"], "cached raster mismatch")
    return grid


def histogram(grid, h, w):
    # Low 4 bits are the nine displacement indices, a zero byte is intra.
    # Include each partially visible block once and exclude fully padded ones.
    v = grid[:, :(h+15)//16, :(w+15)//16]
    mv = v & 15
    codes = np.bincount(mv.ravel(), minlength=9)
    codes[0] -= np.count_nonzero((v & LAST) == 0)
    require(len(codes) == 9 and int(codes.sum()) == np.count_nonzero(v & LAST), "invalid vector mask")
    return dict(zip(DIRECTIONS, map(int, codes), strict=True))


def rate(n, d):
    return round(100*n/d, 7) if d else ""


def rates(c):
    den = c["visible_last"]
    paired = c["paired_scenes"] > 0
    return dict(visible_mv_pct=rate(c["moving"], den), visible_skip_pct=rate(c["skip"], den),
                coded_mv_pct=rate(c["coded_moving"], c["coded_last"]),
                coded_skip_pct=rate(c["coded_skip"], c["coded_last"]),
                ref_visible_mv_pct=rate(c["ref_moving"], den) if paired else "",
                ref_visible_skip_pct=rate(c["ref_skip"], den) if paired else "",
                mv_disagreement_pct=rate(c["different_mv"], den) if paired else "",
                skip_disagreement_pct=rate(c["different_skip"], den) if paired else "")


def compare(lib, directory):
    receipt = directory/"encode.json"
    receipt_hash = filehash(receipt)
    meta = json.loads(receipt.read_text())
    group, profile, scene = directory.relative_to(EVIDENCE).parts
    arch, w, h = meta["arch"], meta["width"], meta["height"]
    require(arch in ("H", "K") and group.startswith("board"+arch) and meta["fps"] == 30 and
            (arch == "K" or h in (360, 480)), f"unexpected stream {directory}")
    source = ("live" if meta["live"] else "camera replay") if scene == "cam" else "benchmark"
    ref_dir, status = control(group, meta)
    info, frames, board = extract(lib, directory)
    gain = meta["gain_code"]
    profile_id = mi.SHAPES.index((w, h))
    scene_id = 17 if scene == "cam" else int(scene)
    for i, frame in enumerate(frames):
        fid = (frame["key"] << 61) | (profile_id << 56) | (gain << 48) | (scene_id << 24) | i
        require(fid == int(frame["frame_id"]), f"unexpected frame ID {directory} frame {i}")
    # Coded an entire 64x64 superblock at the bottom and right edges.
    # Visible counts crop only the fully padded 16x16 blocks.
    visible = np.s_[:, :(h+15)//16, :(w+15)//16]
    hist = histogram(board, h, w)
    require(sum(hist.values()) == info["visible_last_blocks"] and
            sum(hist.values()) - hist["zero"] == info["nonzero_mv_blocks"], "histogram count mismatch")
    identity = dict(group=group, height=h, source=source, gain_code=gain, period=meta.get("period",30),
                    auto_cut=meta.get("auto_cut",group.endswith("-cut")), match=status,
                    reference=ref_dir.parent.parent.name if ref_dir else "")
    counts = dict(scenes=1, paired_scenes=int(ref_dir is not None), frames=len(frames), keys=info["keys"],
                  coded_blocks=info["blocks"], coded_last=info["last_blocks"],
                  coded_moving=info["nonzero_mv_blocks"], coded_skip=info["skip_blocks"],
                  newmv=info["newmv_blocks"], nearestmv=info["nearestmv_blocks"],
                  moving_skip=info["nonzero_mv_skip_blocks"], visible_last=info["visible_last_blocks"],
                  moving=info["visible_nonzero_mv_blocks"], skip=info["visible_skip_blocks"], **hist)
    lineage = dict(scene=scene, native_sha256=meta["native_sha256"], image=info["image"],
                   obu_sha256=info["obu_sha256"], trace_sha256=info["trace_sha256"],
                   encode_sha256=receipt_hash, raster_sha256=info["raster_sha256"])
    if ref_dir:
        ref, units = mi.load(ref_dir)
        for k in PAIR_FIELDS:
            require(meta.get(k) == ref.get(k), f"unmatched {k} at {directory} versus {ref_dir}")
        require(ref["arch"] == identity["reference"][5], "reference architecture mismatch")
        before = baseline(lib, ref_dir, ref)
        require(board.shape == before.shape and np.array_equal(board & LAST, before & LAST),
                "different temporal prediction masks")
        diff = board ^ before
        mv, skip = (diff & 15) != 0, (diff & SKIP) != 0
        onchip = histogram(before, h, w)
        counts.update({"ref_"+k:v for k,v in onchip.items()})
        counts.update(ref_moving=int(np.count_nonzero(before[visible] & 15)),
                      ref_skip=int(np.count_nonzero(before[visible] & SKIP)),
                      different_mv=int(np.count_nonzero(mv[visible])),
                      different_skip=int(np.count_nonzero(skip[visible])),
                      coded_different_mv=int(np.count_nonzero(mv)),
                      coded_different_skip=int(np.count_nonzero(skip)),
                      coded_different_newmv=int(np.count_nonzero(diff & NEW)),
                      coded_different_any=int(np.count_nonzero(diff)),
                      frames_with_different_mv=int(mv.any(axis=(1,2)).sum()),
                      frames_with_different_skip=int(skip.any(axis=(1,2)).sum()),
                      identical_maps=int(not diff.any()),
                      identical_obus=int(meta["obu_sha256"] == ref["obu_sha256"]))
        if counts["identical_obus"]:
            require(counts["identical_maps"], "identical packets decoded to different maps")
        lineage.update(ref_image=ref["image"], ref_obu_sha256=ref["obu_sha256"],
                       ref_encode_sha256=filehash(ref_dir/"encode.json"), ref_raster_sha256=digest(before))
    require(receipt_hash == filehash(receipt), f"receipt changed during decode {directory}")
    return identity, counts, lineage, board, frames


def save_table(path, rows):
    fields = list(dict.fromkeys(k for r in rows for k in r))
    with path.open("x", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def run(args):
    dirs = sorted(p for arg in args.inputs for p in scenes(arg))
    require(len(dirs) == len(set(dirs)), "duplicate captures")
    require(args.expect is None or len(dirs) == args.expect, f"found {len(dirs)} receipts")
    require(re.fullmatch(r"lpddr(?:-[A-Za-z0-9_-]+)?", args.name), "use lpddr or lpddr-NAME")
    lib = library()
    out = RESULTS/args.name
    if not args.dry_run:
        out.mkdir(exist_ok=False)
    rows = []
    totals = defaultdict(Counter)
    fields = None
    for directory in dirs:
        identity, counts, lineage, board, frames = compare(lib, directory)
        for subset in (["all", "pov"] if lineage["scene"] in ("01","02","03","04") else ["all"]):
            totals[tuple(identity.items()), subset].update(counts)
        if not args.dry_run:
            raster = "_".join(directory.relative_to(EVIDENCE).parts)+".npz"
            np.savez_compressed(out/raster, codes=board)
            lineage["raster"] = raster
            with (out/"frames.csv").open("a" if fields else "x",newline="") as stream:
                writer = csv.DictWriter(stream,fieldnames=list(frames[0]))
                if not fields:
                    writer.writeheader()
                    fields = list(frames[0])
                writer.writerows(frames)
        rows.append(dict(**identity, **lineage, **rates(counts), **counts))
    pooled = []
    for (identity, subset), counts in totals.items():
        row = dict(identity, subset=subset, **rates(counts), **counts)
        pooled.append(row)
        if subset == "all":
            print(row["group"],row["height"],row["source"],row["frames"],"frames",
                  row["moving"],"nonzero",row.get("different_mv","n/a"),"MV differences",
                  row.get("different_skip","n/a"),"skip differences")
    if args.dry_run:
        return
    save_table(out/"scenes.csv",rows)
    save_table(out/"summary.csv",pooled)
    proof = dict(status="PASS", scenes=len(rows), decoder=str(PATH), decoder_sha256=LIB_SHA,
                 pictures=sum(x["frames"] for x in rows),
                 matched=sum(x["paired_scenes"] for x in rows), source_batches=CACHED,
                 scripts={s:filehash(HERE/s) for s in ("mi.py","extract.py","lpddr.py")},
                 packet_sha256=filehash(ROOT/"B/encode.py"),
                 csv_sha256={f:filehash(out/f) for f in ("scenes.csv","frames.csv","summary.csv")},
                 bits=dict(skip=SKIP,last=LAST,newmv=NEW,vector_mask=15),
                 offsets_dy_dx_pixels={k:[16*y,16*x] for k,(y,x) in zip(DIRECTIONS,VECTORS,strict=True)},
                 raster="uint8 [frame,y,x] on the padded 16x16 block grid",
                 counts="Visible LAST blocks include partial edges. Coded counts include padding.",
                 direction="Displacement to the previous picture in luma pixels. Histograms use visible LAST.",
                 comparison="Every paired scene matches native bytes, source indices, gain and key schedule. "
                            "An identical map covers reference, vector, skip and NEWMV, excluding coefficients.",
                 subsets="all pools counts for a group and source type. pov covers available clips 01 to 04.")
    (out/"manifest.json").write_text(json.dumps(proof,indent=2)+"\n")
    print(out,proof["scenes"],"scenes",proof["matched"],"matched")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("inputs", nargs="+")
    parser.add_argument("--name",default="lpddr")
    parser.add_argument("--expect",type=int)
    parser.add_argument("--dry-run",action="store_true",help="decode and print only")
    args = parser.parse_args()
    # K additionally supports 720p and 1080p. Both retain the 16x16 profile.
    # Extend the decoder's input dimensions only for this process and restore.
    shapes = mi.SHAPES
    try:
        mi.SHAPES = shapes + ((1280,720),(1920,1080))
        run(args)
    finally:
        mi.SHAPES = shapes


if __name__ == "__main__":
    main()
