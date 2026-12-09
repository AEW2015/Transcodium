#!/usr/bin/env python3
"""Run the opt-in mirrored I16 map bank against the exact 7.714M-cycle control."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import sys

from stage_hot_context import bridge, entropy


HERE = Path(__file__).resolve().parent
MAP_TURNOVER = HERE.parent / "map_turnover"
WINDOW = HERE.parent / "window_renorm"
AVC = HERE.parents[2]
BASE = MAP_TURNOVER / "sony-au0-i16-map-turnover-vcl4.json"
DIRECTED = HERE / "sony-au0-map-hot-context-directed.json"
BRIDGE = "avc_cabac_residual_context.sv"
ENTROPY = "avc_i_row_cross_entropy.sv"
RESULT = "sony-au0-i16-map-hot-context-vcl4.json"
sys.path[:0] = [str(MAP_TURNOVER), str(WINDOW)]
from replay_map_turnover import compile_sources, counters
from replay_window_native import BUDGET, CONTROL, FIRST_MB, GAP, NATIVE, digest, replay, require


def stage(args, baseline, directed):
    files = {}
    for name, expected in baseline["source_sha256"].items():
        options = (args.map / name, args.level / name, args.recent / name, args.native / name, *AVC.rglob(name))
        original = next((p for p in options if p.is_file() and digest(p) == expected), None)
        require(original is not None, f"could not locate pinned map-turnover source {name}")
        if name in (BRIDGE, ENTROPY):
            path = args.output / name
            path.write_text((bridge if name == BRIDGE else entropy)(original.read_text()))
            if name == BRIDGE:
                require(digest(path) == directed["sources_sha256"][BRIDGE], "joined hot bridge differs from directed proof")
            files[name] = path
        else:
            files[name] = original
    for name in ("avc_sony_i16_map_hot_context.sv", "au0_map_hot_monitor.sv"):
        path = HERE / name
        if name in directed["sources_sha256"]:
            require(digest(path) == directed["sources_sha256"][name], "joined hot bank differs from directed proof")
        files[name] = path
    return files


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("oracle", "native", "recent", "level", "map", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--reserve-available-gib", type=float, help="minimum RAM to leave available to concurrent jobs")
    args = parser.parse_args()
    baseline, directed, native, sealed = (json.loads(path.read_text()) for path in (BASE, DIRECTED, NATIVE, CONTROL))
    require(digest(args.map / BASE.name) == digest(BASE) == directed["control_receipt_sha256"] and
            digest(args.native / NATIVE.name) == digest(NATIVE) == sealed["fresh_native_proof_sha256"],
            "native/map control does not match the directed receipt")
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
    args.output.mkdir(mode=0o700)
    model, compiled, memory_before, build_resources = compile_sources(args, stage(args, baseline, directed))
    data = replay(args.output, model, vectors, vcl, control, profile, strip)
    require(data["stock_i420_sha256"] == baseline["stock_i420_sha256"] and
            data["cabac_bits_consumed"] == baseline["cabac_bits_consumed"], "hot context changed VCL4 pixels or bit count")
    labels = ("residual_cycles", "requests", "decisions", "bypasses", "responses", "request_response_turnovers",
              "same_edge_arithmetic_issues", "forwarded_current_context_updates", "lookups", "blocked_requests")
    stats = counters(args.output / "level-turnover.log", labels)
    map_labels = ("dc_map_requests", "ac_map_requests", "dc_map_turnovers", "ac_map_turnovers",
                  "same_edge_arithmetic_issues", "context_lookups", "response_edges_without_offer")
    maps = counters(args.output / "map-turnover.log", map_labels)
    hist_labels = ("index", "requests", "hot_hits", "lookups", "hot_same_edge_issues")
    histogram = [dict(zip(hist_labels, map(int, line.split()), strict=True))
                 for line in (args.output / "map-hot-histogram.log").read_text().splitlines()]
    totals = {name: sum(row[name] for row in histogram) for name in hist_labels[1:]}
    require(all(stats[k] == baseline["turnover"][k] for k in ("requests", "decisions", "bypasses", "responses")) and
            all(maps[k] == baseline["map_attribution"][k] for k in map_labels[:4]) and
            totals["requests"] == directed["native_control_request_attribution"]["unhidden_sig_last_reads"] and
            totals["hot_hits"] > 0 and totals["lookups"] < baseline["map_attribution"]["context_lookups"],
            "measured hot context run changed syntax or did not exercise the mirror")
    result = {"schema": "hawkeye-sony-au0-i16-map-hot-context-vcl4-v1", "physical": False, "native_au": 0,
              "native_vcl": 4, "gap_cycles": GAP, "control_receipt_sha256": digest(BASE),
              "control_slice_cycles": baseline["slice_cycles"], "directed_receipt_sha256": digest(DIRECTED),
              "original_positive_terminate": baseline["original_positive_terminate"], "source_sha256": compiled,
              "savings_vs_map_turnover_cycles": baseline["slice_cycles"] - data["slice_cycles"],
              "remaining_cycles_to_32_hz_slot": data["slice_cycles"] - BUDGET, "turnover": stats, "map_attribution": maps,
              "hot_context": totals, "context_histogram": histogram,
              "build_mem_available_before_compile_kib": memory_before, "build_resources": build_resources, **data}
    (args.output / RESULT).write_text(json.dumps(result, indent=2) + "\n")
    print(f"VCL4 {data['slice_cycles']:,}, saved {result['savings_vs_map_turnover_cycles']:,}; "
          f"{totals['hot_hits']:,} hot hits and {totals['lookups']} lookups among {totals['requests']:,} SIG/LAST bins",
          flush=True)


if __name__ == "__main__":
    main()
