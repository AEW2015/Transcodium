#!/usr/bin/env python3
"""Verify a completed native eight-lane Sony AU0 replay and its actual DDR image."""

from argparse import ArgumentParser
import json
from pathlib import Path

from stage_au0_parallel_replay import INCLUDE, MODEL, RTL_STAGE_SHA, TOP, digest, require
from stage_au0_parallel_picture import NATIVE, PINS


def observe(lines, expected, stalled, *, require_writer_backpressure=True):
    partial = [list(map(int, line.split()[1:])) for line in lines if line.startswith("PARTIAL ")]
    require(partial == [[2, 44, 45, 4]], "missing canceled partial-start and source error probe")
    source_rows = [list(map(int, line.split()[1:])) for line in lines if line.startswith("SLICE ")]
    require(len(source_rows) == 8 and sorted(row[0] for row in source_rows) == list(range(8)), "missing or duplicate lane terminal")
    observations = []
    for row in sorted(source_rows):
        lane, first, last, count, bits, rng, offset, start, last_pixels, terminal, rbsp_bytes, ingress_stalls, pixel_stalls = row
        reference = expected[lane]
        require((first, last, count, bits, rng, offset, rbsp_bytes) == tuple(reference[name] for name in (
            "first_mb", "actual_end_mb", "macroblocks", "ending_cabac_bits", "ending_range", "ending_offset", "rbsp_bytes")) and
            0 < start < last_pixels <= terminal, "lane terminal or raster bounds differ from the original source")
        observations.append({"lane": lane, "vcl": lane + 1, "first_mb": first, "last_mb": last, "macroblocks": count,
                             "positive_terminal_cabac_state": [bits, rng, offset, 1], "rbsp_bytes_consumed": rbsp_bytes,
                             "lane_admission_cycle": start, "last_pixel_cycle": last_pixels, "decoder_terminal_cycle": terminal,
                             "service_cycles_through_last_pixel": last_pixels - start, "ingress_backpressure_cycles": ingress_stalls,
                             "writer_pixel_backpressure_cycles": pixel_stalls})
    summaries = [list(map(int, line.split()[1:])) for line in lines if line.startswith("PICTURE ")]
    require(len(summaries) == 1, "expected one picture publication")
    cycle, sent, mbs, size, pairs, peak, reordered, last_b, last_codec, simultaneous = summaries[0]
    distinct_starts = len({row["lane_admission_cycle"] for row in observations})
    require((sent, mbs, size, pairs, simultaneous) == (sum(row["rbsp_bytes"] for row in expected), 32400, 12441600, 388800, 8) and
            0 < peak <= 64 and cycle > max(last_b, last_codec) and last_codec == max(row["decoder_terminal_cycle"] for row in observations) and
            ((stalled and distinct_starts > 1 and any(row["ingress_backpressure_cycles"] > 0 for row in observations) and
              (not require_writer_backpressure or any(row["writer_pixel_backpressure_cycles"] > 0 for row in observations))) or
             (not stalled and distinct_starts == 1)),
            "parallel fence precedes a terminal or DDR response, or independent stall coverage differs")
    return {"slices": observations, "compressed_rbsp_bytes_consumed": sent, "macroblocks": mbs,
            "published_i420_bytes": size, "matched_aw_w_b_pairs": pairs, "peak_pending_b": peak, "reordered_across_writers_b": reordered,
            "last_ddr_b_cycle": last_b, "last_decoder_terminal_cycle": last_codec, "publication_cycle": cycle,
            "max_concurrently_live_decoders": simultaneous, "partial_epoch_probe": partial[0],
            "one_picture_service_rate_at_assumed_125_mhz": 125_000_000 / cycle}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("rtl_stage", "build", "log", "capture", "receipt"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--stalled", action="store_true")
    args = parser.parse_args()
    require(digest(args.rtl_stage) == RTL_STAGE_SHA and digest(NATIVE) == PINS[NATIVE], "pinned source receipt differs")
    staged, native = (json.loads(path.read_text()) for path in (args.rtl_stage, NATIVE))
    preflight = args.build / "sony-au0-parallel-retimed-replay-preflight.json"
    probe = json.loads(preflight.read_text())
    model = args.build / "obj" / MODEL
    require(probe["rtl_stage_sha256"] == RTL_STAGE_SHA and probe["cpp_syntax_passed"] and
            digest(args.build / INCLUDE.name) == probe["driver_include_sha256"] and
            digest(args.build / f"{TOP.stem}.cpp") == probe["cpp_source_sha256"] and
            digest(args.build / "obj" / f"{MODEL}.h") == probe["top_header_sha256"],
            "linked parallel harness differs from checked source")
    stock = digest(args.capture)
    require(stock == native["stock_i420_sha256"] == staged["stock_i420_sha256"] and args.capture.stat().st_size == 12441600,
            "accepted shared DDR writes do not reproduce independent stock I420")
    outcome = observe(args.log.read_text().splitlines(), native["native_slice_boundaries"], args.stalled)
    result = {"schema": "hawkeye-sony-au0-parallel-retimed-native-v1", "physical": False,
              "scope": "Eight concurrently admitted original AU0 RBSPs and shared simulated DDR AW/W/B",
              "stalled": args.stalled, "rtl_stage_sha256": RTL_STAGE_SHA, "preflight_sha256": digest(preflight),
              "linked_model_sha256": digest(model), "build_resources": (args.build / "build.resources").read_text().strip(),
              "replay_log_sha256": digest(args.log),
              "stock_i420_sha256": stock, "observed": outcome}
    with args.receipt.open("x") as stream:
        stream.write(json.dumps(result, indent=2) + "\n")
    print(f"Published all eight exact Sony AU0 slices in {outcome['publication_cycle']:,} modeled clocks.", flush=True)
