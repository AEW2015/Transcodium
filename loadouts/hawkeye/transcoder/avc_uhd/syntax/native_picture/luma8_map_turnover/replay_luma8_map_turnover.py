#!/usr/bin/env python3
"""Pair the sealed LUMA8 successor cut with the exact 6.981M-cycle AU0 VCL4."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sys

from stage_luma8_map_turnover import successor


HERE = Path(__file__).resolve().parent
MAP_TURNOVER = HERE.parent / "map_turnover"
WINDOW = HERE.parent / "window_renorm"
AVC = HERE.parents[2]
BASE = HERE.parent / "map_hot_context/sony-au0-i16-map-hot-context-vcl4.json"
DIRECTED = HERE / "sony-au0-luma8-map-turnover-directed.json"
LUMA = "avc_cabac_luma8_residual.sv"
LEVEL = "avc_cabac_i16_dc_level.sv"
MONITOR = "au0_lookup_class_monitor.sv"
RESULT = "sony-au0-luma8-map-turnover-vcl4.json"
sys.path[:0] = [str(MAP_TURNOVER), str(WINDOW)]
from replay_map_turnover import compile_sources, counters
from replay_window_native import BUDGET, CONTROL, FIRST_MB, GAP, NATIVE, digest, replay, require


def stage(args, baseline, directed):
    files = {}
    for name, expected in baseline["source_sha256"].items():
        options = (args.hot / name, args.map / name, args.level / name, args.recent / name, args.native / name, *AVC.rglob(name))
        original = next((p for p in options if p.is_file() and digest(p) == expected), None)
        require(original is not None, f"could not locate pinned hot-context source {name}")
        if name == LUMA:
            path = args.output / name
            require(expected == directed["control_luma8_sha256"], "sealed LUMA8 leaf differs from its directed control")
            path.write_text(successor(original.read_text()))
            require(digest(path) == directed["candidate_luma8_sha256"], "joined source differs from the directed LUMA8 leaf")
            files[name] = path
        else:
            files[name] = original
    require(digest(files[LEVEL]) == directed["level_sha256"], "joined level worker differs from the directed test")
    files[MONITOR] = HERE / MONITOR
    return files


def read_classes(path):
    names = ("i16_cbf", "i16_sig", "i16_last", "luma8_sig", "luma8_last", "chroma_cbf", "chroma_sig", "chroma_last",
             "i16_levels", "luma8_levels", "chroma_levels", "other")
    stats = ("decision_requests", "lookups", "same_edge_requests", "same_edge_issues", "responses_without_replacement")
    lines = path.read_text().splitlines()
    values = {}
    for index, (name, line) in enumerate(zip(names, lines[:-1], strict=True)):
        group, *counters = map(int, line.split())
        require(group == index, "lookup class order changed")
        values[name] = dict(zip(stats, counters, strict=True))
    return values, int(lines[-1])


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("oracle", "native", "recent", "level", "map", "hot", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--reserve-available-gib", type=float, help="minimum RAM to leave available to concurrent jobs")
    parser.add_argument("--min-disk-gib", type=float, help="minimum local free space before build")
    args = parser.parse_args()
    baseline, directed, native, sealed = (json.loads(path.read_text()) for path in (BASE, DIRECTED, NATIVE, CONTROL))
    require(digest(args.hot / BASE.name) == digest(BASE) == directed["control_slice_sha256"] and
            digest(args.native / NATIVE.name) == digest(NATIVE) == sealed["fresh_native_proof_sha256"],
            "native/hot-context control does not match the directed receipt")
    vectors = args.native / "private-picture-vectors.txt"
    require(digest(vectors) == sealed["native_vectors_sha256"], "sealed original AU0 vectors changed")
    stock = (args.oracle / "stock.i420").read_bytes()
    require(sha256(stock).hexdigest() == native["stock_i420_sha256"], "stock raster changed")
    case = next(o for o in sealed["observations"] if o["gap_cycles"] == GAP)
    vcl = next(s for s in native["native_slice_boundaries"] if s["first_mb"] == FIRST_MB)
    control = next(s for s in case["slices"] if s["first_mb"] == FIRST_MB)
    profile = next(s for s in case["profile_by_vcl"] if s["first_mb"] == FIRST_MB)
    full_y, first_y, strip_y = 3840 * 2160, FIRST_MB // 240 * 16 * 3840, vcl["macroblocks"] // 240 * 16 * 3840
    cb, cr, strip_c = full_y + first_y // 4, full_y + full_y // 4 + first_y // 4, strip_y // 4
    strip = stock[first_y:first_y + strip_y] + stock[cb:cb + strip_c] + stock[cr:cr + strip_c]
    free = shutil.disk_usage(args.output.parent).free
    if args.min_disk_gib is not None:
        require(free >= args.min_disk_gib * 1024**3, f"disk guard blocked this compile with {free / 1024**3:.2f} GiB free")
    args.output.mkdir(mode=0o700)
    model, compiled, memory_before, build_resources = compile_sources(args, stage(args, baseline, directed))
    data = replay(args.output, model, vectors, vcl, control, profile, strip)
    require(data["stock_i420_sha256"] == baseline["stock_i420_sha256"] and
            data["cabac_bits_consumed"] == baseline["cabac_bits_consumed"], "LUMA8 map turnover changed VCL4 pixels or bit count")
    labels = ("residual_cycles", "requests", "decisions", "bypasses", "responses", "request_response_turnovers",
              "same_edge_arithmetic_issues", "forwarded_current_context_updates", "lookups", "blocked_requests")
    stats = counters(args.output / "level-turnover.log", labels)
    by_class, bypass_terminal = read_classes(args.output / "lookup-classes.log")
    require(all(stats[k] == baseline["turnover"][k] for k in ("requests", "decisions", "bypasses", "responses")) and
            sum(row["lookups"] for row in by_class.values()) == stats["lookups"] and
            sum(row["decision_requests"] for row in by_class.values()) == stats["decisions"] and
            sum(row["responses_without_replacement"] for row in by_class.values()) + bypass_terminal ==
                stats["responses"] - stats["request_response_turnovers"] and
            all(by_class[k]["same_edge_requests"] > 0 for k in ("luma8_sig", "luma8_last")),
            "native syntax, lookup class accounting or LUMA8 turnover coverage changed")
    output = {"schema": "hawkeye-sony-au0-luma8-map-turnover-vcl4-v1", "physical": False, "native_au": 0,
              "native_vcl": 4, "gap_cycles": GAP, "control_receipt_sha256": digest(BASE),
              "control_slice_cycles": baseline["slice_cycles"], "directed_receipt_sha256": digest(DIRECTED),
              "original_positive_terminate": baseline["original_positive_terminate"], "source_sha256": compiled,
              "savings_vs_i16_hot_map_cycles": baseline["slice_cycles"] - data["slice_cycles"],
              "remaining_cycles_to_32_hz_slot": data["slice_cycles"] - BUDGET, "turnover": stats,
              "residual_lookup_classes": by_class, "bypass_responses_without_replacement": bypass_terminal,
              "build_mem_available_before_compile_kib": memory_before, "build_disk_free_before_compile_bytes": free,
              "build_resources": build_resources, **data}
    (args.output / RESULT).write_text(json.dumps(output, indent=2) + "\n")
    print(f"VCL4 {data['slice_cycles']:,}, saved {output['savings_vs_i16_hot_map_cycles']:,}; "
          f"LUMA8 SIG/LAST same-edge requests {by_class['luma8_sig']['same_edge_requests']:,}/"
          f"{by_class['luma8_last']['same_edge_requests']:,}", flush=True)


if __name__ == "__main__":
    main()
