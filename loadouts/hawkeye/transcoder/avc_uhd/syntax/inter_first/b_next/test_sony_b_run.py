#!/usr/bin/env python3
"""Replay a continuous run of native top-row L1 and B spatial Direct macroblocks."""

import argparse
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "direct"))
import test_sony_b_direct as direct
from probe_sony_b_next import DIRECT_PROOF, NATIVE_AU, POC, decode_stock
from stage_b_direct_driver import stage as stage_direct_driver
from stage_mvd_replay import change


BASE = direct.BASE
QPEL = HERE.parent / "qpel"
QPEL_SOURCE = QPEL / "avc_uhd_inter_partition_qpel_predict.sv"
QPEL_PROOF = QPEL / "sony-p-split-qpel-reconstruction.json"


def stage_top(source, work):
    path = direct.stage_top(source, work)
    text = change(path.read_text(), "avc_uhd_inter_first_predict predictor", "avc_uhd_inter_partition_qpel_predict predictor")
    marker = ".mv_x_qpel(mv_x), .mv_y_qpel(mv_y),"
    text = change(text, marker, marker + "\n        .split_8x16(1'b0), .right_mv_x_qpel(16'sd0), .right_mv_y_qpel(16'sd0),")
    path.write_text(text)
    return path


def stage_driver(source, work, last_x):
    driver = stage_direct_driver(source, work)
    text = driver.read_text()
    text = change(text, "struct NativeCase {", f"constexpr unsigned last_macroblock = {last_x};\n\nstruct NativeCase {{")
    text = change(text, "tail_bytes > 0 && tail_bytes < 16", "tail_bytes > 0")
    text = change(text, "sample.x == 1 && source_data == sample.tail", "sample.x > 0 && source_data == sample.tail")
    text = change(text, "dut.slice_l1_handle = sample.x == 0 ? handle : (handle ^ 0xffff);",
                  "dut.slice_l1_handle = sample.direction == 4 ? (handle ^ 0xffff) : handle;")
    text = change(text, "(sample.x == 1 && !drained)", "(sample.x == last_macroblock && !drained)")
    text = change(text, "sample.x == 1 && end_seen && !drained", "sample.x == last_macroblock && end_seen && !drained")
    text = change(text, "sample.x == 1 && end_seen,", "sample.x == last_macroblock && end_seen,")
    text = change(text, "399 + sample.x", "399 + (sample.x != 0)")
    text = change(text, "(sample.x == 0 || bytes_accepted == source_data.size())",
                  "(sample.x < last_macroblock || bytes_accepted == source_data.size())")
    model = runpy.run_path(str(QPEL / "stage_qpel.py"))["FETCH_MODEL"]
    model = change(model, """    const bool right = sample.x == 2 && x >= mb_size / 2;
    const int mv_x = right ? sample.right_mv_x : sample.mv_x;
    const int mv_y = right ? sample.right_mv_y : sample.mv_y;""",
                   "    const int mv_x = sample.mv_x, mv_y = sample.mv_y;")
    text = change(text, "class Predictor {", model + "class Predictor {")
    text = change(text, "        const int mv_x = sample.mv_x, mv_y = sample.mv_y;\n", "")
    first = text.index("            const bool luma = plane == 0;")
    last = text.index("                const unsigned source_x =", first)
    text = text[:first] + """            const auto model = fetch_model(sample, plane, x, y);
            if (dut.fetch_valid && dut.fetch_ready) {
                check(!pending && tap < model.count(), "predictor requested an extra tap or multiple outstanding reads");
                const auto [tap_x, tap_y] = model.position(tap);
""" + text[last:]
    text = change(text, "tap == taps * taps", "tap == model.count()")
    driver.write_text(text)
    return driver


def samples(log):
    levels, pixels = defaultdict(dict), defaultdict(dict)
    for kind, raw in re.findall(r"HAWKEYE_NEXT_(LEVEL|PRED|RECON) ([^\n]+)", log.read_text()):
        poc, x, *fields = raw.split()
        if int(poc) != POC:
            continue
        mb = int(x)
        if kind == "LEVEL":
            category, block, scan, value = map(int, fields)
            key = POC, category, block, scan
            BASE.require(levels[mb].setdefault(key, value) == value, "conflicting original residual observations")
        else:
            plane, values = fields
            key, value = (kind, int(plane)), bytes.fromhex(values)
            BASE.require(pixels[mb].setdefault(key, value) == value, "conflicting original pixel observations")
    return levels, pixels


def syntax_window(fixture, manifest, original, inventory):
    previous_size = original["cabac_window_byte_count"]
    native = BASE.row.original_nal(fixture, manifest, {"au": NATIVE_AU, "first_mb": 0})
    offsets = [i for i in range(56) if sha256(native[i:i + previous_size]).hexdigest() == original["cabac_window_sha256"]]
    BASE.require(len(offsets) == 1, "the verified two-block window must identify the same original slice")
    size = (inventory[-1]["cabac"]["terminate"][0] + 7) // 8
    cabac = native[offsets[0]:offsets[0] + size]
    BASE.require(len(cabac) == size, "extended macroblock window exceeds the verified original slice")
    return cabac


def source_vectors(work, fixture, manifest, headers, log, original, inventory, stock):
    levels, pixels = samples(log)
    headers_by_au, qp_base, matrices, offsets = BASE.trace_sources(headers)
    header = headers_by_au[NATIVE_AU]
    pps, poc, raw_type = (header[key] for key in ("pic_parameter_set_id", "pic_order_cnt_lsb", "slice_type"))
    slice_qp = qp_base[pps] + header["slice_qp_delta"]
    BASE.require((poc, raw_type, slice_qp) == (POC, 6, 23) and header["cabac_init_idc"] == 0 and
                 header["direct_spatial_mv_pred_flag"] == header["disable_deblocking_filter_idc"] == 1,
                 "expected the original unweighted first B slice")
    cabac = syntax_window(fixture, manifest, original, inventory)
    output = work / "private-b-l1-run-vectors.txt"
    outcomes = []
    left_chroma = 0
    with output.open("x") as stream:
        for x, record in enumerate(inventory):
            BASE.require(record["mb_x"] == x, "B source inventory is not continuous")
            steps = record["cabac"]
            inferred = bool(record["direct"])
            grid = record["motion_grid"]
            BASE.require(record["partition_16x16"] and not (record["intra"] or record["skipped"]) and
                         record["spatial_direct"] == record["direct_8x8_inference"] == record["l1_count"] == 1 and
                         record["weighted_bipred_idc"] == 0 and record["transform_8x8"] == 1 and
                         len(grid) == 16 and {item["subblock"] for item in grid} == set(range(16)) and
                         all(item["list"] == 1 and item["ref_idx"] == 0 and item["ffmpeg_ref_poc"] == 65536 for item in grid),
                         f"MB {x} is outside the original single-reference L1 16x16 or spatial Direct branch")
            vectors = {(item["mv_x_qpel"], item["mv_y_qpel"]) for item in grid}
            BASE.require(len(vectors) == 1, f"MB {x} requires independent partition prediction")
            mv_x, mv_y = vectors.pop()
            commits = record["mvd_context_updates"]
            if inferred:
                BASE.require(x and not record["coded_motion"] and not commits and steps["mvd"][:3] == steps["type"][:3] and
                             (mv_x, mv_y) == outcomes[-1]["mv_qpel"], f"MB {x} did not inherit the verified left reference and MV")
                mb_type, direction, type_commits = 0, 4, 2
                mvd_x = mvd_y = 0
            else:
                [coded] = record["coded_motion"]
                mvd_x, mvd_y = coded["mvd_x_qpel"], coded["mvd_y_qpel"]
                BASE.require((coded["list"], coded["subblock"]) == (1, 0) and commits and
                             (coded["predict_x_qpel"] + mvd_x, coded["predict_y_qpel"] + mvd_y) == (mv_x, mv_y),
                             f"MB {x} did not use the observed L1 motion syntax")
                mb_type, direction, type_commits = 2, 2, 4

            prediction = [pixels[x]["PRED", plane] for plane in range(3)]
            reconstruction = [pixels[x]["RECON", plane] for plane in range(3)]
            BASE.require([sha256(p).hexdigest() for p in prediction] == record["prediction_plane_sha256"] and
                         [sha256(p).hexdigest() for p in reconstruction] == record["reconstruction_plane_sha256"] and
                         tuple(reconstruction) == stock[x], f"MB {x} pixel oracle differs from unmodified FFmpeg")
            cbp = steps["cbp"][3]
            chroma = cbp >> 4
            cbp_context = 81 + int(left_chroma == 2) if chroma else 77 + int(left_chroma != 0)
            left_chroma = chroma
            print(NATIVE_AU, raw_type, slice_qp, int.from_bytes(cabac[:2], "big") >> 7, mb_type, direction,
                  *steps["type"][:3], *steps["mvd"][:3], mv_x, mv_y, cabac[:8].hex(),
                  b"".join(prediction).hex(), len(commits), file=stream)
            for commit in commits:
                print(*commit, file=stream)
            print(len(cabac) - 8, cbp, steps["tx"][3], *steps["qp"][3:], *offsets[pps], file=stream)
            for phase in ("cbp", "tx", "qp", "residual", "terminate"):
                print(*steps[phase][:3], file=stream)
            print(cabac[8:].hex(), *(matrices[pps][category].hex() for category in (7, 4, 5)),
                  b"".join(reconstruction).hex(), file=stream)
            blocks = BASE.block_references(levels[x], poc, cbp)
            for block in blocks:
                print(*block, file=stream)
            # The pinned AU 0 I picture supplies the colocated-intra property.
            print(x, mvd_x, mvd_y, *steps["skip"], cbp_context, type_commits, 1, 1, 1, 1, 1, file=stream)
            outcomes.append({"mb_x": x, "direct": inferred, "mv_qpel": (mv_x, mv_y), "mvd_context_commits": len(commits),
                             "cbp": cbp, "qp": record["qp"], "nonzero_levels": record["nonzero_levels"],
                             "terminate": steps["terminate"], "reconstruction_plane_sha256": record["reconstruction_plane_sha256"]})
    return output, cabac, outcomes


def build(work, verilator, last_x):
    entropy, outer = BASE.stage_entropy(BASE.SYNTAX / "pb_mb_type_replay_top.sv",
                                       BASE.MVD / "sony_first_mvd_motion_tb.sv", work)
    driver = BASE.stage_driver(BASE.MOTION / "avc_uhd_inter_first_predict_tb.cpp", work)
    p_entropy = direct.toprow.stage_entropy(entropy, work)
    p_top = direct.toprow.stage_top(outer, work)
    p_tail = direct.toprow.stage_tail(direct.RECON / "avc_cabac_inter_transform8_tail.sv", work)
    p_driver = direct.toprow.stage_driver(driver, work)
    generated = {p.name: p for p in (p_entropy, p_top, p_tail, p_driver)}
    lookup = [direct.NEXT, direct.RECON, BASE.MVD, BASE.MOTION, BASE.SYNTAX, BASE.SYNTAX / "native_first",
              BASE.AVC, BASE.AVC / "residual", BASE.row.CABAC]
    seal = json.loads(direct.SEALED.read_text())["compiled_sources_sha256"]
    references = []
    for name, expected in seal.items():
        paths = [generated[name]] if name in generated else [folder / name for folder in lookup if (folder / name).is_file()]
        BASE.require(len(paths) == 1 and BASE.digest(paths[0]) == expected, f"sealed top-row source differs: {name}")
        references.append(paths[0])
    qpel_hash = json.loads(QPEL_PROOF.read_text())["compiled_sources_sha256"][QPEL_SOURCE.name]
    BASE.require(BASE.digest(QPEL_SOURCE) == qpel_hash, "the standalone-tested quarter-pel source differs")
    sources = [direct.stage_entropy(p_entropy, work), stage_top(p_top, work), stage_driver(p_driver, work, last_x),
               DIRECT_PROOF.parent / "avc_uhd_b_spatial_direct_l1.sv", QPEL_SOURCE]
    sources.extend(path for path in references if path not in (p_entropy, p_top, p_driver) and
                   path.suffix != ".svh" and path.name != "avc_uhd_inter_first_predict.sv")
    lint = work / "lint.vlt"
    lint.write_text('`verilator_config\nlint_off -rule WIDTH -file "*/avc_uhd_dc_transform.sv"\n')
    env = runpy.run_path(str(BASE.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (work / "rtl-build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1",
                        "--Mdir", work / "obj", "--top-module", direct.TOP, f"-I{BASE.row.CABAC}", lint, *sources],
                       env=env(verilator), stdout=output, stderr=subprocess.STDOUT, check=True, timeout=240)
    sources.extend(path for path in references if path.suffix == ".svh")
    return work / "obj" / f"V{direct.TOP}", {path.name: BASE.digest(path) for path in sources}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("work", "fixture", "headers", "prefix", "reference", "oracle_work"):
        parser.add_argument(argument, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--blocks", type=int, default=9)
    args = parser.parse_args()
    args.work.mkdir(mode=0o700, parents=True)
    source_receipt = args.oracle_work / "sony-b-next-inventory.json"
    oracle = json.loads(source_receipt.read_text())
    original = json.loads(DIRECT_PROOF.read_text())
    first = json.loads(direct.toprow.SEALED.read_text())
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    BASE.require(3 <= args.blocks <= len(oracle["macroblocks"]) and oracle["native_au"] == NATIVE_AU and
                 BASE.digest(DIRECT_PROOF) == oracle["verified_two_block_receipt_sha256"] and
                 BASE.digest(manifest_path) == first["packet_manifest_sha256"] == oracle["packet_manifest_sha256"] and
                 BASE.digest(args.prefix) == oracle["native_prefix_sha256"] == original["stock_oracle"]["native_prefix_sha256"] and
                 BASE.digest(args.reference) == first["native_reference_i420_sha256"], "expected sealed Sony B inputs")
    stock = decode_stock(args.ffmpeg, args.prefix, manifest, args.blocks)
    vectors, cabac, expected = source_vectors(args.work, args.fixture, manifest, args.headers,
                                             args.oracle_work / "b-next-probe.log", original,
                                             oracle["macroblocks"][:args.blocks], stock)
    executable, compiled = build(args.work, Path(shutil.which(args.verilator) or args.verilator).resolve(), args.blocks - 1)
    results = []
    for gap in (0, 3):
        run = subprocess.run([executable, args.reference, vectors, str(gap)], text=True,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=90)
        (args.work / f"gaps-{gap}.log").write_text(run.stdout)
        run.check_returncode()
        schedule = []
        for line in run.stdout.splitlines():
            au, x, pixels, mvd_updates, fetches, clamps, tail_updates, *stalls = map(int, line.split())
            BASE.require(au == NATIVE_AU and x == len(schedule) and pixels == 384 and
                         mvd_updates == expected[x]["mvd_context_commits"] and
                         (all(stalls) if gap else not any(stalls)), f"incomplete native B reconstruction at MB {x}")
            schedule.append({"mb_x": x, "prediction_samples": pixels, "reconstruction_samples": pixels,
                             "reference_fetches": fetches, "clamped_fetches": clamps, "mvd_context_commits": mvd_updates,
                             "tail_context_commits": tail_updates, "stalls": stalls})
        BASE.require(len(schedule) == args.blocks, "B replay did not retire the selected original macroblocks")
        results.append({"gap_cycles": gap, "macroblocks": schedule})
    output = args.work / "sony-b-l1-run.json"
    output.write_text(json.dumps({"scope": "native Sony B L1 run from one original CABAC slice start", "native_au": NATIVE_AU,
                                  "physical_hardware": False, "single_slice_start_per_schedule": True,
                                  "checkpoint_seeded": False, "source_inventory_sha256": BASE.digest(source_receipt),
                                  "cabac_window_bytes": len(cabac), "cabac_window_sha256": sha256(cabac).hexdigest(),
                                  "compiled_sources_sha256": compiled, "source_macroblocks": expected, "observations": results},
                                 indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
