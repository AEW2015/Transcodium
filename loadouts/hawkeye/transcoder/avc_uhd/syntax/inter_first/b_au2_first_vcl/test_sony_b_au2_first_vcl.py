#!/usr/bin/env python3
"""Replay native Sony AU2 VCL1 through three intra handoffs and its full drain."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import runpy
import shutil
import subprocess

from probe_sony_b_au2_first_vcl import AU2, COLUMNS, DETAIL, HERE, LAST, REENTRY, REPORT, ROWS, TARGETS, THIRD_INTRA, digest, require, sealed, stock_macroblocks
import test_sony_b_au2_reentry as prior
from stage_au2_first_vcl import stage


BASE, THIRD = prior.BASE, prior.THIRD
PREVIOUS = REENTRY / "sony-b-au2-reentry-rtl.json"
BOUNDED = "sony-b-au2-through-third-intra.json"
FULL = "sony-b-au2-first-vcl-rtl.json"


def build(args, source_proof):
    direct = THIRD.RECT.split.prior.direct
    verilator = Path(shutil.which(args.verilator) or args.verilator).resolve()
    lookup = [args.reentry_work, args.prefix_work, args.third_work, args.luma4_work, args.span_work, args.intra_work,
              args.dispatch_work, args.raster_work, args.grid_work, THIRD.P_STAGE, THIRD.prior.INTER / "intra_chroma",
              direct.RECON, direct.NEXT, BASE.MVD, BASE.MOTION, BASE.SYNTAX, BASE.SYNTAX / "native_first", BASE.SYNTAX / "intra8_two_edges",
              BASE.AVC, BASE.AVC / "residual", BASE.row.CABAC, THIRD.RECT.split.prior.QPEL, THIRD.RECT.split.prior.DIRECT_PROOF.parent]
    sources = {}
    for name, expected in source_proof["compiled_sources_sha256"].items():
        matches = [directory / name for directory in lookup if (directory / name).is_file() and digest(directory / name) == expected]
        require(matches, f"sealed AU2 reentry source differs: {name}")
        sources[name] = matches[0]
    driver = stage(sources.pop(f"{THIRD.TOP}.cpp"), args.work)
    staged = [driver]
    for name in ("b_intra_case.inc", "b_intra_predict.inc", "lint.vlt"):
        path = args.work / name
        shutil.copyfile(sources.pop(name), path)
        staged.append(path)
    environment = runpy.run_path(str(BASE.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (args.work / "rtl-build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1", "--Mdir", args.work / "obj",
                        "--top-module", THIRD.TOP, f"-I{BASE.row.CABAC}", args.work / "lint.vlt", driver,
                        *(path for path in sources.values() if path.suffix != ".svh")], env=environment(verilator),
                       stdout=output, stderr=subprocess.STDOUT, check=True, timeout=240)
    return args.work / "obj" / f"V{THIRD.TOP}", {path.name: digest(path) for path in [*sources.values(), *staged]}


def append_native_end(path, header, rows, stock, details, payload, headers):
    """Append the source's final L1 16x16 block using its positive terminate checkpoint."""
    row = rows[LAST]
    levels, pixels = THIRD.RECT.split.prior.samples(details)
    _, _, weights, offsets = BASE.trace_sources(headers)
    entries = sorted((pos, val) for matrix, _, pos, val in BASE.expected_from_trace(headers)[3][2] if matrix == 3)
    require([pos for pos, _ in entries] == list(range(16)), "missing native inter4 scales")
    matrices = (weights[3][7], bytes(val for _, val in entries), weights[3][4], weights[3][5])
    require(row["partition_16x16"] and row["cbp"] == 0 and row["transform_8x8"] == 0 and
            not (row["skipped"] or row["direct"] or row["intra"]) and len(row["coded_motion"]) == 1 and
            row["cabac"]["terminate"][3] == 1, "original AU2 final L1 macroblock changed")
    mv = row["coded_motion"][0]
    dx, dy = mv["mvd_x_qpel"], mv["mvd_y_qpel"]
    x, y = mv["predict_x_qpel"] + dx, mv["predict_y_qpel"] + dy
    require((mv["list"], mv["subblock"]) == (1, 0) and all(
            (cell["list"], cell["ref_idx"], cell["ffmpeg_ref_poc"], cell["mv_x_qpel"], cell["mv_y_qpel"]) == (1, 0, 65536, x, y)
            for cell in row["motion_grid"]), "original final L1 fetch coordinates differ")
    neighbors = (rows[LAST - 1], rows[LAST - COLUMNS])
    lc, tc = (item["cbp"] >> 4 for item in neighbors)
    cbp_context = 77 + (lc != 0) + 2 * (tc != 0)
    steps, updates = row["cabac"], row["mvd_context_updates"]
    prediction = tuple(pixels[LAST]["PRED", plane] for plane in range(3))
    require(prediction == stock[LAST] and tuple(pixels[LAST]["RECON", plane] for plane in range(3)) == stock[LAST] and
            steps["skip"][4] == 24 + sum(not item["skipped"] for item in neighbors), "final stock pixels or skip context changed")
    with path.open("a") as output:
        print(AU2, 6, header["slice_qp_y"], header["initial_cabac_offset"], 2, 2, *steps["type"][:3], *steps["mvd"][:3],
              x, y, payload[:8].hex(), b"".join(prediction).hex(), len(updates), file=output)
        for update in updates:
            print(*update, file=output)
        print(0, 0, 0, row["qp"], row["qp_delta"], *offsets[3], file=output)
        for phase in ("cbp", "tx", "qp", "residual", "terminate"):
            print(*steps.get(phase, steps["cbp"])[:3], file=output)
        print(*(item.hex() for item in matrices), b"".join(prediction).hex(), file=output)
        for block in BASE.block_references(levels[LAST], THIRD.RECT.split.POC, 0):
            print(*block, file=output)
        print(LAST, dx, dy, *steps["skip"], cbp_context, 4, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0,
              sum(item["transform_8x8"] for item in neighbors), *([0] * 8), file=output)


def verify_log(log, rows, previous, gap, intra_cases, payload_size, last):
    lines = log.read_bytes().splitlines(keepends=True)
    previous_end = next(index for index, line in enumerate(lines) if line.startswith(b"LIVE_INTER 533 "))
    sealed_bytes = b"".join(lines[:previous_end + 1]) + lines[previous_end].replace(b"LIVE_INTER", b"WINDOW_END", 1)
    require(sha256(sealed_bytes).hexdigest() == previous["verilator_log_sha256"], "complete AU2 run changed the sealed MB0–532 log")
    address, stats = 0, Counter()
    checkpoints, events = {}, {}
    positive = bounded = None
    bottom_edges = []
    retained_modes = None
    third_metrics = None
    for line_index, line in enumerate(lines):
        tag, *fields = line.split()
        values = list(map(int, fields))
        if tag == b"VCL_START":
            require(address == 0 and values == [0, 0, 0, 9, 510, 452], "original Sony AU2 CABAC start differs")
        elif tag in (b"INTER_PREFIX", b"INTRA_PREFIX", b"LIVE_INTER", b"WINDOW_END"):
            require(values[0] == address and values[1:5] == rows[address - 1]["cabac"]["terminate"] and
                    (values[1] + 7) // 8 <= values[5] <= payload_size, f"live native AU2 state differs at MB{address}")
            checkpoints[(tag.decode(), address)] = values
            if tag == b"WINDOW_END":
                bounded = values
            if tag == b"LIVE_INTER" and address == THIRD_INTRA + 2:
                third_metrics = {"macroblocks": address, "inter": dict(stats), "stock_matched_i420_samples": address * 384,
                                 "native_checkpoint": values, "prefix_log_sha256": sha256(b"".join(lines[:line_index + 1])).hexdigest()}
        elif tag == b"VCL_END":
            require(last == LAST and address == LAST and values == [LAST, *rows[LAST]["cabac"]["terminate"], payload_size],
                    "positive original AU2 terminator or byte drain differs")
            positive = values
        elif tag == b"PRIOR_INTRA_CONTEXT":
            expected = intra_cases[1]
            require(address == TARGETS[1] and values == [address, expected["expected_context_at_first_chroma_bin"],
                                                         expected["source_luma_mode_edges"][1], 1], "second intra mode history differs")
            retained_modes = values
        elif tag == b"INTRA":
            mb, pixels, blocks, edges, stalls = values
            require(mb == address and mb in TARGETS and (pixels, blocks, edges) == (384, 14, 75) and bool(stalls) == bool(gap),
                    "native AU2 intra samples, residual slots or stalls differ")
            events[mb] = {"intra_mb": mb, "samples": pixels, "causal_input_samples": edges, "residual_slots": blocks}
            address += 1
        elif tag == b"INTRA_EDGES":
            mb, samples = values
            require(mb + 1 == address and samples == 64 and mb in events, "native AU2 intra edge publication differs")
            events[mb]["committed_edge_samples"] = samples
        elif tag == b"REENTRY":
            mb, samples = values
            require(mb + 1 == address and samples == 32 and mb - 1 in events, "native AU2 inter successor lost its intra west edge")
            events[mb - 1].update({"inter_successor": mb, "west_edge_readback_samples": samples})
        elif tag == b"INTRA_TOP_EDGE":
            mb, intra, samples = values
            require(mb + 1 == address and intra + COLUMNS == mb and intra in events and samples == 32,
                    "native AU2 above edge readback differs")
            bottom_edges.append(values)
        else:
            mb, pixels, mvd, fetches, clamps, tail, *stalls = values
            require(int(tag) == AU2 and (mb, pixels, mvd) == (address, 384, len(rows[address]["mvd_context_updates"])) and
                    (not rows[address]["skipped"] or tail == 0) and len(stalls) == 4 and (all(stalls) if gap else not any(stalls)),
                    f"native AU2 inter result differs at MB{address}")
            stats.update(dict(zip(THIRD.prior.COUNTERS, (pixels, pixels, fetches, clamps, mvd, tail), strict=True)))
            address += 1
    require(list(events) == list(TARGETS) and retained_modes and third_metrics and address == last + 1 and
            bottom_edges == [[intra + COLUMNS, intra, 32] for intra in TARGETS[1:] if intra + COLUMNS <= last] and
            ((positive and bounded is None) if last == LAST else (bounded and positive is None)) and
            all("inter_successor" in event for event in events.values()), "incomplete native Sony AU2 VCL1 evidence")
    for event in events.values():
        mb = event["intra_mb"]
        event["native_terminate"] = checkpoints[("INTRA_PREFIX", mb + 1)]
        event["inter_successor_terminate"] = checkpoints[("LIVE_INTER", mb + 2)]
    third_metrics["native_intra_and_reentry"] = list(events.values())
    return {"gap_cycles": gap, "macroblocks": address, "inter": dict(stats), "stock_matched_i420_samples": address * 384,
            "native_intra_and_reentry": list(events.values()), "intra_top_edges_reused": bottom_edges,
            "second_intra_top_mode_history": retained_modes, "native_terminate_and_bytes": positive,
            "bounded_native_checkpoint": bounded, "verilator_log_sha256": digest(log), "through_third_intra": third_metrics}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "oracle", "fixture", "headers", "prefix", "reference", "reentry_work", "prefix_work", "third_work", "grid_work",
                 "raster_work", "dispatch_work", "intra_work", "span_work", "luma4_work"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--through-third", action="store_true")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    args.work.mkdir(mode=0o700, parents=True)
    audit = json.loads(sealed.AU2_SOURCE.read_text())
    source = json.loads((HERE / REPORT).read_text())
    prev = json.loads(PREVIOUS.read_text())
    header = audit["slices"][0]
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    details, source_rows = args.oracle / DETAIL, args.oracle / ROWS
    require(digest(args.oracle / REPORT) == digest(HERE / REPORT) and
            digest(args.reentry_work / PREVIOUS.name) == digest(PREVIOUS) and digest(details) == source["normalized_trace_sha256"] and
            digest(source_rows) == source["detailed_rows_sha256"] and digest(args.reference) == audit["required_local_au0_i420_sha256"] and
            digest(args.prefix) == audit["source_prefix_sha256"] and digest(manifest_path) == audit["packet_manifest_sha256"],
            "sealed AU2 source, predecessor, or reference changed")
    last = THIRD_INTRA + 1 if args.through_third else LAST
    require(not any(item["address"] <= last for item in source["unsupported"]) and
            not any(address <= last for address in source["inter4_addresses"]), "this run needs an additional native syntax path")
    rows = json.loads(source_rows.read_text())
    ordered = sorted(range(4), key=lambda au: manifest["packets"][au]["display_index"])
    stock = stock_macroblocks(args.ffmpeg, args.prefix, ordered, audit["stock_au2_i420_sha256"])
    rbsp = BASE.row.original_nal(args.fixture, manifest, {"au": AU2, "first_mb": 0})
    payload = rbsp[header["cabac_rbsp_byte_offset"]:]
    require(sha256(payload).hexdigest() == header["cabac_sha256"] and len(payload) == header["cabac_payload_bytes"],
            "original AU2 VCL1 payload differs")
    inter = args.work / "private-native-au2-inter.txt"
    prior.inter_vectors(inter, header, rows[:LAST if last == LAST else last + 1], stock, details, payload, args.headers)
    if last == LAST:
        append_native_end(inter, header, rows, stock, details, payload, args.headers)
    cases = prior.intra_vectors(args.work, rows, stock, details, args.headers, source["native_intra"])
    intra_paths, intra_sources = zip(*cases, strict=True)
    require([digest(path) for path in intra_paths[:2]] == prev["intra_vectors_sha256"], "sealed AU2 intra fixtures changed")
    executable, compiled = build(args, prev)
    observations = []
    for gap, previous in zip((0, 3), prev["observations"], strict=True):
        log = args.work / f"gaps-{gap}.log"
        with log.open("x") as output:
            subprocess.run([executable, args.reference, str(gap), str(last), inter, *intra_paths, str(int(last == LAST))],
                           stdout=output, stderr=subprocess.STDOUT, check=True, timeout=720)
        observations.append(verify_log(log, rows, previous, gap, intra_sources, len(payload), last))
    output = args.work / (FULL if last == LAST else "sony-b-au2-third-only-rtl.json")
    result = {"native_au": AU2, "physical_hardware": False, "checkpoint_seeded": False, "native_first_mb": 0, "native_last_mb": last,
              "native_vcl_fully_consumed": last == LAST, "sealed_reentry_rtl_sha256": digest(PREVIOUS), "source_audit_sha256": digest(HERE / REPORT),
              "required_au0_i420_sha256": digest(args.reference), "original_cabac_sha256": sha256(payload).hexdigest(),
              "inter_vectors_sha256": digest(inter), "intra_vectors_sha256": [digest(path) for path in intra_paths],
              "intra_sources": list(intra_sources), "compiled_sources_sha256": compiled, "observations": observations}
    output.write_text(json.dumps(result, indent=2) + "\n")
    bounded = args.work / BOUNDED
    bounded.write_text(json.dumps({"native_au": AU2, "physical_hardware": False, "native_first_mb": 0, "native_last_mb": THIRD_INTRA + 1,
                                   "parent_rtl_receipt_sha256": digest(output), "intra_sources": list(intra_sources),
                                   "observations": [{"gap_cycles": obs["gap_cycles"], **obs["through_third_intra"]} for obs in observations]},
                                  indent=2) + "\n")
    print(output)
    print(bounded)


if __name__ == "__main__":
    main()
