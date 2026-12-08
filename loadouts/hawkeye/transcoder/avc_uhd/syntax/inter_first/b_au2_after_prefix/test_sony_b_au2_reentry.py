#!/usr/bin/env python3
"""Verify both AU2 I_8x8 handoffs and their live returns to native B inter."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import runpy
import shutil
import subprocess

from probe_sony_b_au2_reentry import AU2, COLUMNS, DETAIL, HERE, LAST, PREFIX, REPORT, ROWS, TARGETS, digest, require, sealed, stock_macroblocks
from test_sony_b_au2_prefix import BASE, THIRD
from stage_au2_reentry import stage


PREFIX_RTL = PREFIX / "sony-b-au2-prefix-rtl.json"


def build(args, seal):
    direct = THIRD.RECT.split.prior.direct
    verilator = Path(shutil.which(args.verilator) or args.verilator).resolve()
    lookup = [args.prefix_work, args.third_work, args.luma4_work, args.span_work, args.intra_work, args.dispatch_work, args.raster_work,
              args.grid_work, THIRD.P_STAGE, THIRD.prior.INTER / "intra_chroma", direct.RECON, direct.NEXT,
              BASE.MVD, BASE.MOTION, BASE.SYNTAX, BASE.SYNTAX / "native_first", BASE.SYNTAX / "intra8_two_edges",
              BASE.AVC, BASE.AVC / "residual", BASE.row.CABAC, THIRD.RECT.split.prior.QPEL,
              THIRD.RECT.split.prior.DIRECT_PROOF.parent]
    sources = {}
    for name, expected in seal["compiled_sources_sha256"].items():
        matches = [folder / name for folder in lookup if (folder / name).is_file() and digest(folder / name) == expected]
        require(matches, f"sealed AU2 prefix source differs: {name}")
        sources[name] = matches[0]
    driver = stage(sources.pop(f"{THIRD.TOP}.cpp"), sources.pop("b_intra_case.inc"), sources.pop("b_intra_predict.inc"), args.work)
    lint = args.work / "lint.vlt"
    shutil.copyfile(sources.pop("lint.vlt"), lint)
    environment = runpy.run_path(str(BASE.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (args.work / "rtl-build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1", "--Mdir", args.work / "obj",
                        "--top-module", THIRD.TOP, f"-I{BASE.row.CABAC}", lint, driver,
                        *(path for path in sources.values() if path.suffix != ".svh")], env=environment(verilator),
                       stdout=output, stderr=subprocess.STDOUT, check=True, timeout=240)
    paths = [*sources.values(), driver, lint, args.work / "b_intra_case.inc", args.work / "b_intra_predict.inc"]
    return args.work / "obj" / f"V{THIRD.TOP}", {path.name: digest(path) for path in paths}


def inter_vectors(path, header, rows, stock, detail, payload, headers):
    levels, pixels = THIRD.RECT.split.prior.samples(detail)
    _, _, weights, offsets = BASE.trace_sources(headers)
    entries = sorted((pos, val) for category, _, pos, val in BASE.expected_from_trace(headers)[3][2] if category == 3)
    require([pos for pos, _ in entries] == list(range(16)), "missing native inter4 scaling list")
    matrices = (weights[3][7], bytes(val for _, val in entries), weights[3][4], weights[3][5])
    retired = []
    with path.open("x") as output:
        for address, row in enumerate(rows):
            require(address == row["mb_address"] and tuple(pixels[address]["RECON", plane] for plane in range(3)) == stock[address],
                    f"native AU2 stock reconstruction differs at MB{address}")
            if row["intra"]:
                retired.append(dict.fromkeys(range(16), THIRD.prior.INTRA_CELL))
                continue
            geometry, motion, edges = THIRD.prior.motion_record({**row, "mb_address": THIRD.START + address}, retired)
            retired.append(edges)
            direct, skipped = bool(row["direct"]), bool(row["skipped"])
            horizontal, vertical, grid = geometry == "16x8", geometry == "8x16", geometry == "8x8"
            mb_type = 0 if direct else {"16x16": 2, "16x8": 6, "8x16": 7, "8x8": 22}[geometry]
            direction, type_commits = (4 if direct else 5 if grid else 2), (1 if skipped else 2 if direct else 7 if grid or horizontal or vertical else 4)
            cbp, transform = row["cbp"], row["transform_8x8"]
            steps, updates = row["cabac"], row["mvd_context_updates"]
            left = rows[address - 1] if row["mb_x"] else None
            top = rows[address - COLUMNS] if address >= COLUMNS else None
            neighbors = [item for item in (left, top) if item]
            require(steps["skip"][4] == 24 + sum(not item["skipped"] for item in neighbors) and steps["terminate"][3] == 0,
                    f"source AU2 skip context or native terminate differs at MB{address}")
            lc, tc = (item["cbp"] >> 4 if item else 0 for item in (left, top))
            cbp_context = 81 + (lc == 2) + 2 * (tc == 2) if cbp >> 4 else 77 + (lc != 0) + 2 * (tc != 0)
            prediction = [pixels[address]["PRED", plane] for plane in range(3)]
            require([sha256(plane).hexdigest() for plane in prediction] == row["prediction_plane_sha256"] and
                    (cbp or tuple(prediction) == stock[address]), f"stock AU2 predictor differs at MB{address}")
            print(AU2, 6, header["slice_qp_y"], header["initial_cabac_offset"], mb_type, direction,
                  *steps.get("type", steps["skip"])[:3], *steps.get("mvd", steps["skip"])[:3],
                  *motion[0][2:], payload[:8].hex(), b"".join(prediction).hex(), len(updates), file=output)
            for update in updates:
                print(*update, file=output)
            print(len(payload) - 8 if address == 0 else 0, cbp, transform, row["qp"], row["qp_delta"], *offsets[3], file=output)
            for key in ("cbp", "tx", "qp", "residual", "terminate"):
                print(*steps.get(key, steps.get("cbp", steps["skip"]))[:3], file=output)
            if address == 0:
                print(payload[8:].hex(), file=output)
            print(*(item.hex() for item in matrices), b"".join(stock[address]).hex(), file=output)
            block_refs = THIRD.prior.luma4_references if not transform and (cbp & 15) else BASE.block_references
            for block in block_refs(levels[address], THIRD.RECT.split.POC, cbp):
                print(*block, file=output)
            motion += [(0, 0, 0, 0)] * (4 - len(motion))
            print(address, *motion[0][:2], *steps["skip"], cbp_context, type_commits, 1, 1, 1, 1, 1,
                  int(horizontal), *motion[1], int(vertical), int(grid), sum(item["transform_8x8"] for item in neighbors),
                  *motion[2], *motion[3], file=output)


def intra_vectors(work, rows, stock, detail, headers, cases):
    source = BASE.expected_from_trace(headers)[3][2]
    weights = []
    for category, size in ((6, 64), (1, 16), (2, 16)):
        raster = sorted((position, weight) for matrix, _, position, weight in source if matrix == category)
        require([pos for pos, _ in raster] == list(range(size)), "missing native I_8x8 scaling list")
        weights.append(bytes(value for _, value in raster))
    levels, _ = THIRD.RECT.split.prior.samples(detail)
    prior = {}
    results = []
    for case in cases:
        address = case["address"]
        require(case["transform_8x8"] == 1, f"native intra at MB{address} needs a different mode worker")
        phases = rows[address]["cabac"]
        modes = [item["values"][-1] for item in case["modes"] if item["stage"] == "luma"]
        transform, = [item["values"] for item in case["modes"] if item["stage"] == "transform"]
        chroma, = [item["values"] for item in case["modes"] if item["stage"] == "chroma"]
        require(len(modes) == 4 and phases["terminate"][3] == 0, "incomplete native I_8x8 mode or termination trace")
        word = sum(modes[2 * (y // 2) + x // 2] << (4 * (4 * y + x)) for y in range(4) for x in range(4))
        luma, cb, cr = stock[address]
        tiled = b"".join(luma[16 * y + x:16 * y + x + 8] for origin in (0, 8) for x in (0, 8) for y in range(origin, origin + 8))
        above, west, above_right, above_left = (stock[index] for index in (address - COLUMNS, address - 1, address - COLUMNS + 1, address - COLUMNS - 1))
        edges = (above[0][-16:] + west[0][15::16] + above_right[0][-16:-8] + above[1][-8:] + west[1][7::8] +
                 above[2][-8:] + west[2][7::8] + bytes(plane[-1] for plane in above_left))
        left_word, left_chroma = prior.get(address - 1, (0x2222222222222222, 0))
        above_word, above_chroma = prior.get(address - COLUMNS, (0x2222222222222222, 0))
        left_modes = sum(((left_word >> (4 * (4 * y + 3))) & 15) << (4 * y) for y in range(4))
        top_modes = above_word >> 48
        path = work / f"private-intra-{address}.txt"
        cbp = rows[address]["cbp"]
        with path.open("x") as output:
            print(address, cbp & 15, cbp >> 4, chroma[-2], rows[address]["qp"], rows[address]["qp_delta"], f"{word:x}", file=output)
            print(left_modes, top_modes, int(bool(left_chroma)), int(bool(above_chroma)), file=output)
            print(*phases["skip"], file=output)
            for state in (rows[address - 1]["cabac"]["terminate"], phases["type"], transform, chroma,
                          phases["qp"], phases["residual"], phases["terminate"]):
                print(*state[:3], file=output)
            for block in BASE.block_references(levels[address], THIRD.RECT.split.POC, cbp):
                print(*block, file=output)
            print(edges.hex(), weights[0].hex(), (tiled + cb + cr).hex(), weights[1].hex(), weights[2].hex(), file=output)
        results.append((path, {"address": address, "luma_modes": modes, "chroma_mode": chroma[-2],
                               "expected_context_at_first_chroma_bin": 64 + bool(left_chroma) + bool(above_chroma),
                               "source_luma_mode_edges": [left_modes, top_modes], "top_chroma_mode_nonzero": bool(above_chroma),
                               "causal_edge_samples_sha256": sha256(edges).hexdigest()}))
        prior[address] = (word, chroma[-2])
    return results


def verify_log(log, rows, prior, gap, intra_cases, cabac_size):
    raw = log.read_bytes().splitlines(keepends=True)
    sealed_end = next(i for i, line in enumerate(raw) if line.startswith(b"INTRA_PREFIX 292 "))
    require(sha256(b"".join(raw[:sealed_end + 1])).hexdigest() == prior["verilator_log_sha256"],
            "the extended AU2 replay changed the sealed MB0–291 trace")
    stats, events, checkpoints = Counter(), {}, {}
    address = 0
    prior_mode = None
    bounded = None
    for line in raw:
        tag, *fields = line.split()
        values = list(map(int, fields))
        if tag == b"VCL_START":
            require(address == 0 and values == prior["native_start"], "original AU2 slice start differs")
        elif tag in (b"INTER_PREFIX", b"INTRA_PREFIX", b"LIVE_INTER", b"WINDOW_END"):
            next_mb = values[0]
            require(next_mb == address and values[1:5] == rows[address - 1]["cabac"]["terminate"] and
                    (values[1] + 7) // 8 <= values[5] <= cabac_size, f"live native AU2 state differs at MB{address}")
            if tag == b"WINDOW_END":
                bounded = values
            else:
                checkpoints[(tag.decode(), next_mb)] = values
        elif tag == b"PRIOR_INTRA_CONTEXT":
            addr, context, top, nonzero = values
            expected = intra_cases[1]
            require(addr == address == expected["address"] and context == expected["expected_context_at_first_chroma_bin"] and
                    top == expected["source_luma_mode_edges"][1] and nonzero == expected["top_chroma_mode_nonzero"],
                    "second AU2 intra did not reuse the first intra mode history")
            prior_mode = values
        elif tag == b"INTRA":
            mb, pixels, blocks, edges, stalls = values
            require(mb == address and (pixels, blocks, edges) == (384, 14, 75) and (bool(stalls) == bool(gap)),
                    f"native AU2 intra samples, coefficient slots, or stalls differ at MB{address}")
            events[mb] = {"intra_macroblock": mb, "intra_samples": pixels, "causal_input_samples": edges, "mode_coefficient_slots": blocks}
            address += 1
        elif tag == b"INTRA_EDGES":
            mb, edges = values
            require(mb + 1 == address and edges == 64 and mb in events, "native AU2 intra edge publication differs")
            events[mb]["committed_edge_samples"] = edges
        elif tag == b"REENTRY":
            mb, edges = values
            require(mb + 1 == address and edges == 32 and mb - 1 in events, "native inter successor did not read its intra west edge")
            events[mb - 1].update({"inter_successor": mb, "west_edge_readback_samples": edges})
        else:
            mb, pixels, mvd, fetches, clamps, tail, *stalls = values
            require(int(tag) == AU2 and (mb, pixels, mvd) == (address, 384, len(rows[address]["mvd_context_updates"])) and
                    (not rows[address]["skipped"] or tail == 0) and len(stalls) == 4 and (all(stalls) if gap else not any(stalls)),
                    f"native AU2 inter proof differs at MB{address}")
            stats.update(dict(zip(THIRD.prior.COUNTERS, (pixels, pixels, fetches, clamps, mvd, tail), strict=True)))
            address += 1
    require(list(events) == list(TARGETS) and prior_mode and bounded and address == LAST + 1 and
            all("inter_successor" in event for event in events.values()), "incomplete two-intra AU2 reentry proof")
    for event in events.values():
        mb = event["intra_macroblock"]
        event["native_terminate"] = checkpoints[("INTRA_PREFIX", mb + 1)]
        event["inter_successor_terminate"] = checkpoints[("LIVE_INTER", mb + 2)]
    return {"gap_cycles": gap, "macroblocks": address, "stock_matched_i420_samples": stats["reconstruction_samples"] + 384 * len(events),
            "inter": dict(stats), "native_intra_and_successors": list(events.values()), "second_intra_top_mode_history": prior_mode,
            "final_native_terminate": bounded, "verilator_log_sha256": digest(log)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "oracle", "fixture", "headers", "prefix", "reference", "prefix_work", "third_work", "grid_work", "raster_work",
                 "dispatch_work", "intra_work", "span_work", "luma4_work"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    args.work.mkdir(mode=0o700, parents=True)
    source = json.loads((HERE / REPORT).read_text())
    audit = json.loads(sealed.AU2_SOURCE.read_text())
    prefix = json.loads(PREFIX_RTL.read_text())
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    details = args.oracle / DETAIL
    source_rows = args.oracle / ROWS
    require(digest(args.oracle / REPORT) == digest(HERE / REPORT) and not source["inter4_addresses"] and
            digest(args.prefix_work / PREFIX_RTL.name) == digest(PREFIX_RTL) and digest(details) == source["normalized_trace_sha256"] and
            digest(source_rows) == source["detailed_rows_sha256"] and digest(args.reference) == audit["required_local_au0_i420_sha256"] and
            digest(args.prefix) == audit["source_prefix_sha256"] and digest(manifest_path) == audit["packet_manifest_sha256"],
            "expected the sealed native AU2 source and prefix replay")
    rows = json.loads(source_rows.read_text())
    ordered = sorted(range(4), key=lambda au: manifest["packets"][au]["display_index"])
    stock = stock_macroblocks(args.ffmpeg, args.prefix, ordered, audit["stock_au2_i420_sha256"])
    header = audit["slices"][0]
    rbsp = BASE.row.original_nal(args.fixture, manifest, {"au": AU2, "first_mb": 0})
    payload = rbsp[header["cabac_rbsp_byte_offset"]:]
    require(sha256(payload).hexdigest() == header["cabac_sha256"] and len(payload) == header["cabac_payload_bytes"],
            "original AU2 first VCL bytes changed")
    inter = args.work / "private-au2-inter.txt"
    inter_vectors(inter, header, rows, stock, details, payload, args.headers)
    intra = intra_vectors(args.work, rows, stock, details, args.headers, source["native_intra"])
    intra_paths, intra_cases = zip(*intra, strict=True)
    earlier = args.prefix_work / "private-native-au2-intra.txt"
    first_case = intra_paths[0].read_bytes().splitlines(keepends=True)
    require(sha256(b"".join(first_case[:1] + first_case[2:])).hexdigest() == prefix["intra_vector_sha256"] == digest(earlier),
            "building the two-intra case changed the sealed first intra fixture")
    executable, compiled = build(args, prefix)
    observations = []
    for gap, sealed_run in zip((0, 3), prefix["observations"], strict=True):
        log = args.work / f"gaps-{gap}.log"
        with log.open("x") as output:
            subprocess.run([executable, args.reference, str(gap), str(LAST), inter, *intra_paths], stdout=output,
                           stderr=subprocess.STDOUT, check=True, timeout=420)
        observations.append(verify_log(log, rows, sealed_run, gap, intra_cases, len(payload)))
    result = {"native_au": AU2, "physical_hardware": False, "checkpoint_seeded": False, "native_first_mb": 0, "native_last_mb": LAST,
              "native_vcl_fully_consumed": False, "sealed_prefix_rtl_sha256": digest(PREFIX_RTL), "source_audit_sha256": digest(HERE / REPORT),
              "required_au0_i420_sha256": digest(args.reference), "original_cabac_sha256": sha256(payload).hexdigest(),
              "inter_vectors_sha256": digest(inter), "intra_vectors_sha256": [digest(path) for path in intra_paths],
              "intra_sources": list(intra_cases), "compiled_sources_sha256": compiled, "observations": observations}
    path = args.work / "sony-b-au2-reentry-rtl.json"
    path.write_text(json.dumps(result, indent=2) + "\n")
    print(path)


if __name__ == "__main__":
    main()
