#!/usr/bin/env python3
"""Check the original B slice-3 I_8x8 handoff and live return to L1 prediction."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import runpy
import shutil
import subprocess

from probe_b_intra import COUNT, DISPATCH, FULL, RECEIPT, START, STOCK_LOG, TARGET, picture, stock_prefix
from stage_b_intra import HERE, INTER, TOP, adjacent, chroma, stage_case_header, stage_driver, stage_edges, stage_entropy, stage_local_modes, stage_motion, stage_predict_header, stage_top


BASE, RECT = picture.first_rtl.BASE, picture.first_rtl.RECT
AUDIT = HERE / RECEIPT
PREVIOUS = DISPATCH / "sony-b-dispatch.json"
COUNTERS = picture.first_rtl.COUNTERS


def vectors(args, rows, trace, identity, manifest, stock):
    levels, pixels = RECT.split.prior.samples(args.oracle_work / STOCK_LOG)
    _, _, inter_matrices, offsets = BASE.trace_sources(args.headers)
    native = BASE.row.original_nal(args.fixture, manifest, {"au": picture.NATIVE_AU, "first_mb": START})
    offset = identity["cabac_rbsp_byte_offset"]
    length = (rows[-1]["cabac"]["terminate"][0] + 7) // 8
    cabac = native[offset:offset + length]
    initial = int.from_bytes(cabac[:2], "big") >> 7
    BASE.require(len(cabac) == length and sha256(native).hexdigest() == identity["rbsp_sha256"] and
                 initial == identity["initial_cabac_offset"], "unexpected third B VCL payload or initial state")
    inter = args.work / "private-b-third-inter-vectors.txt"
    intra = args.work / "private-b-native-intra-vector.txt"
    retired = []
    with inter.open("x") as out:
        for index, row in enumerate(rows):
            address = START + index
            BASE.require(row["mb_address"] == address and row["source_slice"] == 3 and
                         tuple(pixels[index]["RECON", plane] for plane in range(3)) == stock[index],
                         f"third B VCL source pixels or address changed at MB {address}")
            if address == TARGET:
                BASE.require(row["intra"] and row["transform_8x8"], "expected original B I_8x8 macroblock")
                retired.append(dict.fromkeys(range(16)))
                continue
            local = {**row, "mb_address": index, "mb_y": 0}
            geometry, motion, edges = picture.first_rtl.raster.parse_motion(local, retired)
            retired.append(edges)
            direct, skipped = row["direct"], row["skipped"]
            grid, horizontal, vertical = geometry == "8x8", geometry == "16x8", geometry == "8x16"
            mb_type = 0 if direct else {"16x16": 2, "16x8": 6, "8x16": 7, "8x8": 22}[geometry]
            direction = 4 if direct else 5 if grid else 2
            type_commits = 1 if skipped else 2 if direct else 7 if grid or horizontal or vertical else 4
            cbp, transform = row["cbp"], row["transform_8x8"]
            BASE.require(transform or not (cbp & 15), "unexpected 4x4 luma residual in third B slice prefix")
            steps, commits = row["cabac"], row["mvd_context_updates"]
            left = rows[index - 1] if index else None
            BASE.require(steps["skip"][4] == 24 + bool(left and not left["skipped"]), "incorrect third VCL skip context")
            chroma = left["cbp"] >> 4 if left else 0
            cbp_context = 81 + (chroma == 2) if cbp >> 4 else 77 + (chroma != 0)
            pred = [pixels[index]["PRED", plane] for plane in range(3)]
            BASE.require([sha256(plane).hexdigest() for plane in pred] == row["prediction_plane_sha256"] and
                         (cbp or tuple(pred) == stock[index]), "original B prediction reference changed")
            print(picture.NATIVE_AU, identity["raw_slice_type"], identity["slice_qp_y"], initial, mb_type, direction,
                  *steps.get("type", steps["skip"])[:3], *steps.get("mvd", steps["skip"])[:3], *motion[0][2:],
                  cabac[:8].hex(), b"".join(pred).hex(), len(commits), file=out)
            for update in commits:
                print(*update, file=out)
            print(len(cabac) - 8, cbp, transform, row["qp"], row["qp_delta"], *offsets[3], file=out)
            for state in ("cbp", "tx", "qp", "residual", "terminate"):
                print(*steps.get(state, steps.get("cbp", steps["skip"]))[:3], file=out)
            print(cabac[8:].hex(), *(inter_matrices[3][i].hex() for i in (7, 4, 5)), b"".join(stock[index]).hex(), file=out)
            for block in BASE.block_references(levels[index], RECT.split.POC, cbp):
                print(*block, file=out)
            motion += [(0, 0, 0, 0)] * (4 - len(motion))
            print(address, *motion[0][:2], *steps["skip"], cbp_context, type_commits, 1, 1, 1, 1, 1,
                  int(horizontal), *motion[1], int(vertical), int(grid), int(left["transform_8x8"]) if left else 0,
                  *motion[2], *motion[3], file=out)
    index = TARGET - START
    row = rows[index]
    cabac_phases = row["cabac"]
    modes = [entry[-1] for entry in trace["luma"]]
    luma_word = sum(modes[2*(y//2) + x//2] << (4*(4*y + x)) for y in range(4) for x in range(4))
    luma, cb, cr = stock[index]
    tiles = b"".join(luma[16*r+x:16*r+x+8] for y in (0, 8) for x in (0, 8) for r in range(y, y+8))
    west_y, west_cb, west_cr = (plane[size - 1::size] for plane, size in zip(stock[index - 1], (16, 8, 8), strict=True))
    edges = bytes(16) + west_y + bytes(16) + west_cb + bytes(8) + west_cr + bytes(3)
    entries = BASE.expected_from_trace(args.headers)[3][2]
    weights = []
    for matrix, size in ((6, 64), (1, 16), (2, 16)):
        raster = sorted((position, weight) for category, _, position, weight in entries if category == matrix)
        BASE.require([pos for pos, _ in raster] == list(range(size)), "missing source intra scaling list")
        weights.append(bytes(weight for _, weight in raster))
    with intra.open("x") as out:
        print(TARGET, row["cbp"] & 15, row["cbp"] >> 4, trace["chroma"][-2], row["qp"], row["qp_delta"],
              f"{luma_word:x}", file=out)
        print(*cabac_phases["skip"], file=out)
        for checkpoint in (rows[index - 1]["cabac"]["terminate"], cabac_phases["type"], trace["transform"],
                           trace["chroma"], cabac_phases["qp"], cabac_phases["residual"], cabac_phases["terminate"]):
            print(*checkpoint[:3], file=out)
        for block in BASE.block_references(levels[index], RECT.split.POC, row["cbp"]):
            print(*block, file=out)
        print(edges.hex(), weights[0].hex(), (tiles + cb + cr).hex(), weights[1].hex(), weights[2].hex(), file=out)
    return inter, intra, cabac


def build(args, previous):
    direct = RECT.split.prior.direct
    verilator = Path(shutil.which(args.verilator) or args.verilator).resolve()
    lookup = [args.dispatch_work, args.raster_work, args.grid_work, direct.RECON, direct.NEXT,
              BASE.MVD, BASE.MOTION, BASE.SYNTAX, BASE.SYNTAX / "native_first", BASE.AVC, BASE.AVC / "residual",
              BASE.row.CABAC, RECT.split.prior.QPEL, RECT.split.prior.DIRECT_PROOF.parent]
    sources = {}
    for name, expected in previous["compiled_sources_sha256"].items():
        matching = [folder / name for folder in lookup if (folder / name).is_file() and BASE.digest(folder / name) == expected]
        BASE.require(matching, f"seal does not match source {name}")
        sources[name] = matching[0]
    work = args.work
    handoff = INTER / "intra_handoff"
    staged = [stage_entropy(sources.pop("pb_b_dispatch_replay_top.sv"), work),
              stage_top(sources.pop("sony_b_dispatch_tb.sv"), work),
              stage_driver(sources.pop("sony_b_dispatch_tb.cpp"), work, START + COUNT - 1),
              stage_motion(sources.pop("avc_cabac_b_l1_dispatch_motion.sv"), work),
              stage_edges(handoff / "avc_uhd_raster_pixel_edges.sv", work),
              adjacent.stage_intra_worker(handoff / "avc_cabac_p_intra8_handoff.sv", work),
              chroma.stage_reconstruction(handoff / "avc_uhd_p_intra8_reconstruct.sv", work),
              stage_local_modes(INTER / "intra_adjacent/avc_uhd_p_raster_intra_modes.sv", work),
              INTER / "intra_chroma/avc_uhd_intra420_chroma_residual.sv"]
    includes = [stage_case_header(work), stage_predict_header(work)]
    staged.extend(BASE.SYNTAX / filename for filename in ("avc_cabac_i_pred.sv", "avc_cabac_i_cbp_qp.sv"))
    staged.extend(BASE.AVC / filename for filename in ("avc_uhd_intra8_predict.sv", "avc_uhd_intra8_reconstruct.sv",
                                                     "avc_uhd_chroma_intra_predict.sv"))
    staged.append(BASE.SYNTAX / "intra8_two_edges/avc_uhd_intra8_block_edges.sv")
    staged.extend(source for source in sources.values() if source.suffix != ".svh")
    lint = work / "lint.vlt"
    lint.write_text('`verilator_config\nlint_off -rule WIDTH -file "*/avc_uhd_dc_transform.sv"\n')
    env = runpy.run_path(str(BASE.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (work / "rtl-build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1",
                        "--Mdir", work / "obj", "--top-module", TOP, f"-I{BASE.row.CABAC}", lint, *staged],
                       env=env(verilator), stdout=output, stderr=subprocess.STDOUT, check=True, timeout=240)
    staged.extend(source for source in sources.values() if source.suffix == ".svh")
    staged.extend(includes)
    return work / "obj" / f"V{TOP}", {path.name: BASE.digest(path) for path in staged}


def replay(args, executable, inter, intra, rows, previous):
    prior = [args.first_vcl_work / "private-b-raster-vectors.txt", args.dispatch_work / "private-b-second-vcl-vectors.txt"] if args.first_vcl_work else []
    observations = []
    for gap, control in zip((0, 3), previous["observations"], strict=True):
        log = args.work / f"gaps-{gap}.log"
        with log.open("x") as output:
            subprocess.run([executable, args.reference, str(gap), intra, *prior, inter], stdout=output,
                           stderr=subprocess.STDOUT, check=True, timeout=720)
        lines = log.read_bytes().splitlines(keepends=True)
        if prior:
            BASE.require(sha256(b"".join(lines[:START])).hexdigest() == control["two_vcl_log_sha256"],
                         "embedded B intra changed the first two sealed VCLs")
            lines = lines[START:]
        counted, intra_observation, committed = Counter(), None, False
        address = START
        for line in lines:
            fields = line.split()
            if fields[0] == b"INTRA":
                mb, pixels, blocks, edge_inputs, stalls = map(int, fields[1:])
                BASE.require(address == mb == TARGET and (pixels, blocks, edge_inputs) == (384, 14, 32) and
                             bool(stalls) == bool(gap), "unexpected B I_8x8 coverage")
                intra_observation = {"reconstruction_samples": pixels, "coefficient_blocks": blocks,
                                     "causal_west_samples": edge_inputs, "pixel_stall_cycles": stalls}
                address += 1
            elif fields[0] == b"INTRA_EDGES":
                BASE.require(address == TARGET + 1 and tuple(map(int, fields[1:])) == (TARGET, 64),
                             "B I_8x8 edge-store publication is incomplete")
                committed = True
            else:
                au, x, pixels, mvd, fetches, clamps, tail, *stalls = map(int, fields)
                BASE.require((au, x, pixels, mvd) == (picture.NATIVE_AU, address, 384, len(rows[address - START]["mvd_context_updates"])) and
                             (all(stalls) if gap else not any(stalls)), f"B inter replay differs at MB {address}")
                counted.update(dict(zip(COUNTERS, (pixels, pixels, fetches, clamps, mvd, tail), strict=True)))
                address += 1
        BASE.require(address == START + COUNT and intra_observation and committed, "third B slice prefix or intra handoff stopped early")
        observations.append({"gap_cycles": gap, "first_mb": 0 if prior else START, "third_prefix_macroblocks": COUNT,
                             "inter": dict(counted), "intra": intra_observation, "committed_edge_samples": 64,
                             "following_inter_west_samples": 32, "verilator_log_sha256": BASE.digest(log)})
    return observations


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "fixture", "headers", "prefix", "reference", "oracle_work", "grid_work", "raster_work", "dispatch_work"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--first-vcl-work", type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    args.work.mkdir(mode=0o700, parents=True)
    audit = json.loads(AUDIT.read_text())
    sealed = json.loads(RECT.split.DIRECT.toprow.SEALED.read_text())
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    inventory_path = args.oracle_work / FULL
    BASE.require(BASE.digest(inventory_path) == audit["source_inventory_sha256"] and
                 BASE.digest(args.prefix) == audit["source_prefix_sha256"] and
                 BASE.digest(args.reference) == sealed["native_reference_i420_sha256"] and
                 BASE.digest(manifest_path) == sealed["packet_manifest_sha256"], "expected sealed original B source and reference")
    identity = picture.picture_headers(args.headers, args.fixture, manifest)[2]
    BASE.require(identity == audit["third_native_vcl"], "third original B header differs")
    source = json.loads(inventory_path.read_text())
    rows, trace = source["rows"], source["intra"]
    stock = stock_prefix(args.ffmpeg, args.prefix, manifest)
    inter, intra, cabac = vectors(args, rows, trace, identity, manifest, stock)
    previous = json.loads(PREVIOUS.read_text())
    executable, compiled = build(args, previous)
    observations = replay(args, executable, inter, intra, rows, previous)
    output = args.work / "sony-b-intra.json"
    output.write_text(json.dumps({"native_au": picture.NATIVE_AU, "physical_hardware": False,
                                  "continued_from_first_vcl": bool(args.first_vcl_work), "checkpoint_seeded": False,
                                  "original_third_vcl": identity, "first_verified_macroblock": 0 if args.first_vcl_work else START,
                                  "last_verified_macroblock": rows[-1]["mb_address"], "intra_address": TARGET,
                                  "intra_modes": [item[-1] for item in trace["luma"]], "intra_chroma_mode": trace["chroma"][-2],
                                  "first_resumed_motion": rows[TARGET - START + 1]["coded_motion"],
                                  "native_window_bytes": len(cabac), "native_window_sha256": sha256(cabac).hexdigest(),
                                  "last_terminate": rows[-1]["cabac"]["terminate"], "source_inventory_sha256": BASE.digest(AUDIT),
                                  "two_slice_rtl_sha256": BASE.digest(PREVIOUS), "compiled_sources_sha256": compiled,
                                  "observations": observations}, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
