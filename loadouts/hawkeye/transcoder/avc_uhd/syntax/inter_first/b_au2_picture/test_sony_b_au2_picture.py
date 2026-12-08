#!/usr/bin/env python3
"""Decode original AU2 VCLs in one RTL instance and capture the UHD raster."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import runpy
import shutil
import subprocess

from probe_sony_b_au2_picture import AU2, COLUMNS, FIRST, HERE, REPORT, TOTAL, first, macroblocks, stock
import test_sony_b_au2_first_vcl as first_rtl
from stage_au2_picture import RASTER, stage


BASE, THIRD = first_rtl.BASE, first_rtl.THIRD
FIRST_PROOF = FIRST / first_rtl.FULL
RESULT = "sony-b-au2-picture-rtl.json"


def build(args, sealed):
    direct = THIRD.RECT.split.prior.direct
    verilator = Path(shutil.which(args.verilator) or args.verilator).resolve()
    lookup = [args.first_work, args.reentry_work, args.prefix_work, args.third_work, args.luma4_work, args.span_work, args.intra_work,
              args.dispatch_work, args.raster_work, args.grid_work, THIRD.P_STAGE, THIRD.prior.INTER / "intra_chroma", direct.RECON,
              direct.NEXT, BASE.MVD, BASE.MOTION, BASE.SYNTAX, BASE.SYNTAX / "native_first", BASE.SYNTAX / "intra8_two_edges",
              BASE.AVC, BASE.AVC / "residual", BASE.row.CABAC, THIRD.RECT.split.prior.QPEL, THIRD.RECT.split.prior.DIRECT_PROOF.parent]
    sources = {}
    for name, expected in sealed["compiled_sources_sha256"].items():
        matches = [directory / name for directory in lookup if (directory / name).is_file() and first.digest(directory / name) == expected]
        first.require(matches, f"sealed AU2 first-VCL RTL source differs: {name}")
        sources[name] = matches[0]
    driver = stage(sources.pop(f"{THIRD.TOP}.cpp"), sources.pop("b_intra_predict.inc"), args.work)
    lint = args.work / "lint.vlt"
    for name in ("b_intra_case.inc", "lint.vlt"):
        shutil.copyfile(sources.pop(name), args.work / name)
    env = runpy.run_path(str(BASE.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (args.work / "rtl-build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1", "--Mdir", args.work / "obj",
                        "--top-module", THIRD.TOP, f"-I{BASE.row.CABAC}", lint, driver,
                        *(path for path in sources.values() if path.suffix != ".svh")], env=env(verilator),
                       stdout=output, stderr=subprocess.STDOUT, check=True, timeout=240)
    staged = [driver, lint, args.work / RASTER.name, args.work / "b_intra_case.inc", args.work / "b_intra_predict.inc"]
    return args.work / "obj" / f"V{THIRD.TOP}", {path.name: first.digest(path) for path in [*staged, *sources.values()]}


def vectors(path, header, rows, stock_pixels, detail, payload, headers):
    levels, pixels = THIRD.RECT.split.prior.samples(detail)
    _, _, weights, offsets = BASE.trace_sources(headers)
    entries = sorted((pos, val) for category, _, pos, val in BASE.expected_from_trace(headers)[3][2] if category == 3)
    first.require([pos for pos, _ in entries] == list(range(16)), "missing native inter4 scale list")
    matrices = (weights[3][7], bytes(val for _, val in entries), weights[3][4], weights[3][5])
    retired = []
    with path.open("x") as output:
        for index, row in enumerate(rows):
            address = header["first_mb"] + index
            first.require(address == row["mb_address"] and tuple(pixels[index]["RECON", plane] for plane in range(3)) == stock_pixels[index],
                          f"native AU2 stock reconstruction differs at MB{address}")
            if row["intra"]:
                retired.append(dict.fromkeys(range(16), THIRD.prior.INTRA_CELL))
                continue
            geometry, motion, edges = THIRD.prior.motion_record({**row, "mb_address": THIRD.START + index}, retired)
            retired.append(edges)
            direct, skipped = bool(row["direct"]), bool(row["skipped"])
            horizontal, vertical, grid = geometry == "16x8", geometry == "8x16", geometry == "8x8"
            kind = 0 if direct else {"16x16": 2, "16x8": 6, "8x16": 7, "8x8": 22}[geometry]
            direction = 4 if direct else 5 if grid else 2
            type_commits = 1 if skipped else 2 if direct else 7 if grid or horizontal or vertical else 4
            cbp, transform = row["cbp"], row["transform_8x8"]
            steps, updates = row["cabac"], row["mvd_context_updates"]
            left = rows[index - 1] if row["mb_x"] else None
            top = rows[index - COLUMNS] if index >= COLUMNS else None
            neighbors = [item for item in (left, top) if item]
            first.require(steps["skip"][4] == 24 + sum(not item["skipped"] for item in neighbors) and
                          steps["terminate"][3] == (address == header["last_mb"]), f"native AU2 slice ended early at MB{address}")
            lc, tc = (item["cbp"] >> 4 if item else 0 for item in (left, top))
            cbp_context = 81 + (lc == 2) + 2 * (tc == 2) if cbp >> 4 else 77 + (lc != 0) + 2 * (tc != 0)
            prediction = [pixels[index]["PRED", plane] for plane in range(3)]
            first.require([sha256(plane).hexdigest() for plane in prediction] == row["prediction_plane_sha256"] and
                          (cbp or tuple(prediction) == stock_pixels[index]), f"native AU2 prediction differs at MB{address}")
            print(AU2, 6, header["slice_qp_y"], header["initial_cabac_offset"], kind, direction,
                  *steps.get("type", steps["skip"])[:3], *steps.get("mvd", steps["skip"])[:3], *motion[0][2:],
                  payload[:8].hex(), b"".join(prediction).hex(), len(updates), file=output)
            for update in updates:
                print(*update, file=output)
            print(len(payload) - 8 if index == 0 else 0, cbp, transform, row["qp"], row["qp_delta"], *offsets[3], file=output)
            for checkpoint in ("cbp", "tx", "qp", "residual", "terminate"):
                print(*steps.get(checkpoint, steps.get("cbp", steps["skip"]))[:3], file=output)
            if index == 0:
                print(payload[8:].hex(), file=output)
            print(*(item.hex() for item in matrices), b"".join(stock_pixels[index]).hex(), file=output)
            refs = THIRD.prior.luma4_references if not transform and (cbp & 15) else BASE.block_references
            for block in refs(levels[index], THIRD.RECT.split.POC, cbp):
                print(*block, file=output)
            motion += [(0, 0, 0, 0)] * (4 - len(motion))
            print(address, *motion[0][:2], *steps["skip"], cbp_context, type_commits, 1, 1, 1, 1, 1,
                  int(horizontal), *motion[1], int(vertical), int(grid), sum(item["transform_8x8"] for item in neighbors),
                  *motion[2], *motion[3], file=output)


def intra_vectors(work, header, rows, stock_pixels, detail, headers):
    start = header["first_mb"]
    local = [{**case, "address": case["address"] - start} for case in header["intra"]]
    first.require(all(case["address"] >= COLUMNS and 0 < case["address"] % COLUMNS < COLUMNS - 1 for case in local),
                  "native AU2 I_8x8 requires both causal edges in these VCLs")
    inputs = first_rtl.prior.intra_vectors(work, rows, stock_pixels, detail, headers, local)
    adjusted = []
    for path, case in inputs:
        address = case["address"] + start
        text = path.read_text().split(maxsplit=1)[1]
        if start:
            path.unlink()
            path = work / f"private-intra-{address}.txt"
            path.write_text(f"{address} {text}")
        adjusted.append((path, {**case, "address": address}))
    return adjusted


def prepare(args, headers, manifest, raster, sealed):
    result, plan = [], args.work / "private-au2-vcls.txt"
    with plan.open("x") as output:
        for header in headers:
            ordinal = header["slice_number"]
            directory = args.work / f"vcl-{ordinal}"
            directory.mkdir(mode=0o700)
            detail = args.oracle / f"private-vcl-{ordinal}-details.log"
            rows_path = args.oracle / f"private-vcl-{ordinal}-rows.json"
            first.require(not header["unsupported"] and first.digest(detail) == header["normalized_trace_sha256"] and
                          first.digest(rows_path) == header["detailed_rows_sha256"], f"missing supported source proof for AU2 VCL{ordinal}")
            rows = json.loads(rows_path.read_text())
            start, last = header["first_mb"], header["last_mb"]
            stock_pixels = macroblocks(raster, start, last)
            rbsp = BASE.row.original_nal(args.fixture, manifest, {"au": AU2, "first_mb": start})
            payload = rbsp[header["cabac_rbsp_byte_offset"]:]
            first.require(len(payload) == header["cabac_payload_bytes"] and sha256(payload).hexdigest() == header["cabac_sha256"],
                          f"native AU2 VCL{ordinal} payload changed")
            inter = directory / "private-native-inter.txt"
            vectors(inter, header, rows, stock_pixels, detail, payload, args.headers)
            intra = intra_vectors(directory, header, rows, stock_pixels, detail, args.headers)
            paths = [inter, *(path for path, _ in intra)]
            hashes = {path.name: first.digest(path) for path in paths}
            if ordinal == 1:
                first.require(hashes[inter.name] == sealed["inter_vectors_sha256"] and
                              [hashes[path.name] for path, _ in intra] == sealed["intra_vectors_sha256"], "picture VCL1 stimulus changed")
            flags = THIRD.edge_flags(rows, detail, set(header["inter4_addresses"]))
            print(start, last, len(intra), *(path.relative_to(args.work) for path in paths), file=output)
            result.append({"source": header, "rows": rows, "vectors_sha256": hashes, "causal_inter4": flags,
                           "intra": {entry["address"]: entry for _, entry in intra}})
    return result, plan


def verify_slice(lines, gap, item, prior=None):
    source, rows, flags, intra = (item[key] for key in ("source", "rows", "causal_inter4", "intra"))
    start, last = source["first_mb"], source["last_mb"]
    address, stats, observed_intra, observed_inter4 = start, Counter(), {}, []
    prior_modes, top_edges, ended = [], [], None
    first.require(lines[0].startswith(b"VCL_START ") and sum(line.startswith(b"VCL_START ") for line in lines) == 1,
                  "missing or duplicate native AU2 start")
    for line in lines:
        tag, *fields = line.split()
        values = list(map(int, fields))
        if tag == b"VCL_START":
            first.require(values == [start, 0, 0, 9, 510, source["initial_cabac_offset"]], "native AU2 slice arithmetic start differs")
        elif tag == b"INTER4":
            mb, slots, left, above = values
            first.require(mb == address and slots == 26 and (left, above) == flags[mb], "native AU2 inter4 coefficient or edge differs")
            observed_inter4.append(mb)
        elif tag in (b"INTER_PREFIX", b"INTRA_PREFIX", b"LIVE_INTER"):
            first.require(values[0] == address and values[1:5] == rows[address - start - 1]["cabac"]["terminate"],
                          f"live native AU2 CABAC state differs at MB{address}")
        elif tag == b"INTRA":
            mb, pixels, slots, edge, stalls = values
            first.require(mb == address and mb in intra and (pixels, slots, edge) == (384, 14, 75) and bool(stalls) == bool(gap),
                          "native AU2 intra result, coefficient slots, or stalls differ")
            observed_intra[mb] = {"address": mb, "samples": pixels, "residual_slots": slots, "causal_input_samples": edge}
            address += 1
        elif tag == b"INTRA_EDGES":
            mb, samples = values
            first.require(address == mb + 1 and mb in observed_intra and samples == 64, "native AU2 intra edge publication differs")
            observed_intra[mb]["committed_edge_samples"] = samples
        elif tag == b"REENTRY":
            mb, samples = values
            first.require(address == mb + 1 and mb - 1 in observed_intra and samples == 32, "native AU2 intra west edge readback differs")
            observed_intra[mb - 1]["west_edge_readback_samples"] = samples
        elif tag == b"INTRA_TOP_EDGE":
            mb, orig, samples = values
            first.require(address == mb + 1 and orig + COLUMNS == mb and orig in intra and samples == 32, "native AU2 top edge readback differs")
            top_edges.append(values)
        elif tag == b"PRIOR_INTRA_CONTEXT":
            mb, ctx, top, chroma = values
            case = intra.get(mb)
            first.require(mb == address and case and (ctx, top, chroma) == (case["expected_context_at_first_chroma_bin"],
                          case["source_luma_mode_edges"][1], int(case["top_chroma_mode_nonzero"])), "native AU2 retained intra mode differs")
            prior_modes.append(values)
        elif tag == b"VCL_END":
            first.require(ended is None and address == last and values == [last, *source["native_terminate"], source["cabac_payload_bytes"]],
                          "native AU2 positive terminate or complete byte drain differs")
            ended = values
        else:
            mb, pixels, mvd, fetches, clamps, tail, *stalls = values
            row = rows[address - start]
            first.require((int(tag), mb, pixels, mvd) == (AU2, address, 384, len(row["mvd_context_updates"])) and
                          (not row["skipped"] or tail == 0) and len(stalls) == 4 and (all(stalls) if gap else not any(stalls)),
                          f"native AU2 inter comparison differs at MB{address}")
            stats.update(dict(zip(THIRD.prior.COUNTERS, (pixels, pixels, fetches, clamps, mvd, tail), strict=True)))
            address += 1
    expected_top = [[mb + COLUMNS, mb, 32] for index, mb in enumerate(intra)
                    if mb + COLUMNS <= last and (index + 1 == len(intra) or mb + COLUMNS < list(intra)[index + 1])]
    first.require(address == last + 1 and ended and observed_inter4 == source["inter4_addresses"] and list(observed_intra) == list(intra) and
                  all("west_edge_readback_samples" in values for values in observed_intra.values()) and top_edges == expected_top,
                  "incomplete original AU2 VCL or intra edge coverage")
    digest = sha256(b"".join(lines)).hexdigest()
    if prior:
        first.require(digest == prior["verilator_log_sha256"], "whole AU2 run changed the exact sealed first-VCL log")
    return {"native_au": AU2, "slice_number": source["slice_number"], "first_mb": start, "last_mb": last, "gap_cycles": gap,
            "macroblocks": len(rows), "stock_matched_i420_samples": len(rows) * 384, "inter": dict(stats),
            "native_terminate_and_bytes": ended, "native_intra": list(observed_intra.values()), "prior_intra_mode_history": prior_modes,
            "intra_top_edges_reused": top_edges, "native_inter4_mb_count": len(observed_inter4),
            "native_inter4_residual_slots": 26 * len(observed_inter4), "vectors_sha256": item["vectors_sha256"], "verilator_log_sha256": digest}


def replay(args, executable, plan, prepared, raster, sealed, gap, capture):
    path = args.work / f"sony-au2-gap-{gap}.i420"
    command = [executable, args.reference, str(gap), plan, args.work, path if capture else "-"]
    log = args.work / f"gaps-{gap}.log"
    observations, lines = [], []
    is_end = False
    with log.open("xb") as output, subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as process:
        try:
            for line in process.stdout:
                output.write(line)
                lines.append(line)
                if is_end:
                    item = prepared[len(observations)]
                    original = next(obs for obs in sealed["observations"] if obs["gap_cycles"] == gap) if item["source"]["slice_number"] == 1 else None
                    result = verify_slice(lines, gap, item, original)
                    receipt = args.work / f"sony-au2-vcl-{result['slice_number']}-gap-{gap}.json"
                    receipt.write_text(json.dumps(result, indent=2) + "\n")
                    observations.append({**result, "receipt_sha256": first.digest(receipt)})
                    print(receipt, flush=True)
                    lines = []
                is_end = line.startswith(b"VCL_END ")
            first.require(process.wait(timeout=60) == 0 and not lines and len(observations) == len(prepared),
                          f"native AU2 replay incomplete, see {log}")
        except BaseException:
            if process.poll() is None:
                process.kill()
            raise
    run = {"gap_cycles": gap, "observations": observations, "verilator_log_sha256": first.digest(log)}
    if capture:
        pixels = path.read_bytes()
        first.require(pixels == raster, "complete native AU2 I420 capture differs from stock FFmpeg")
        y, c = 3840 * 2160, 1920 * 1080
        run.update(assembled_i420_sha256=sha256(pixels).hexdigest(),
                   assembled_planes_sha256=[sha256(plane).hexdigest() for plane in (pixels[:y], pixels[y:y+c], pixels[y+c:])],
                   stock_matched_i420_samples=len(pixels))
    return run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "oracle", "fixture", "headers", "prefix", "reference", "first_work", "reentry_work", "prefix_work", "third_work",
                 "grid_work", "raster_work", "dispatch_work", "intra_work", "span_work", "luma4_work"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--first-slice", type=int, choices=range(1, 9), default=1)
    parser.add_argument("--last-slice", type=int, choices=range(1, 9), default=8)
    parser.add_argument("--gap", type=int, choices=(0, 3), action="append", dest="gaps")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    args.work.mkdir(mode=0o700, parents=True)
    first.require(args.first_slice <= args.last_slice, "AU2 VCL selection must be contiguous and forward")
    source = json.loads((HERE / REPORT).read_text())
    sealed = json.loads(FIRST_PROOF.read_text())
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    first.require(first.digest(args.oracle / REPORT) == first.digest(HERE / REPORT) and
                  first.digest(args.first_work / FIRST_PROOF.name) == first.digest(FIRST_PROOF) and
                  first.digest(args.reference) == sealed["required_au0_i420_sha256"] and first.digest(args.prefix) == source["source_prefix_sha256"] and
                  first.digest(manifest_path) == source["packet_manifest_sha256"], "sealed native Sony AU2 input or AU0 reference changed")
    ordered = sorted(range(4), key=lambda au: manifest["packets"][au]["display_index"])
    raster = stock(args.ffmpeg, args.prefix, ordered, source["stock_au2_i420_sha256"])
    selected = source["slices"][args.first_slice - 1:args.last_slice]
    prepared, plan = prepare(args, selected, manifest, raster, sealed)
    executable, compiled = build(args, sealed)
    capture = args.first_slice == 1 and args.last_slice == 8
    observations = [replay(args, executable, plan, prepared, raster, sealed, gap, capture) for gap in (args.gaps or [0])]
    packet = manifest["packets"][AU2]
    receipt = args.work / RESULT
    receipt.write_text(json.dumps({"native_au": AU2, "presentation_index": packet["display_index"], "source_pts": packet["pts"],
                                   "source_dts": packet["dts"], "source_time_base": manifest["time_base"], "physical_hardware": False,
                                   "global_reset_between_vcl": False, "full_i420_raster": capture, "native_vcls": list(range(args.first_slice, args.last_slice + 1)),
                                   "required_au0_i420_sha256": first.digest(args.reference), "packet_manifest_sha256": source["packet_manifest_sha256"],
                                   "stock_i420_sha256": source["stock_au2_i420_sha256"], "source_audit_sha256": first.digest(HERE / REPORT),
                                   "prior_first_vcl_rtl_sha256": first.digest(FIRST_PROOF), "compiled_sources_sha256": compiled,
                                   "observations": observations}, indent=2) + "\n")
    print(receipt, flush=True)


if __name__ == "__main__":
    main()
