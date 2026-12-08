#!/usr/bin/env python3
"""Reconstruct three consecutive original Sony P macroblocks with quarter-pel motion."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
SPLIT = HERE.parent / "split"
sys.path.insert(0, str(SPLIT))
import test_sony_p_split as split
from stage_qpel import VIDEO_TOP, stage_driver, stage_top


BASE = split.BASE
SEALED = SPLIT / "sony-p-split-motion.json"


def extend_vectors(work, previous, fixture, manifest, split_receipt):
    phases = split_receipt["stock_source_references"][2]["stock_cabac_checkpoints"]
    first = manifest["packets"][3]
    BASE.require(first["pts"] == 5005, "expected the original P access unit")
    native = BASE.row.original_nal(fixture, manifest, {"au": 3, "first_mb": 0})
    previous_length = split_receipt["cabac_window_byte_count"]
    origins = [start for start in range(56)
               if sha256(native[start:start + previous_length]).hexdigest() == split_receipt["cabac_window_sha256"]]
    BASE.require(len(origins) == 1, "verified motion prefix did not identify the original P slice")
    length = (phases["terminate"][0] + 7) // 8
    cabac = native[origins[0]:origins[0] + length]
    BASE.require(len(cabac) == length, "incomplete original post-motion byte window")
    extended = work / "private-p-split-qpel-vectors.txt"
    lines = previous.read_text().splitlines()
    cursor = 0
    for expected_mb in (0, 1, 2):
        motion = lines[cursor].split()
        geometry_line = cursor + 1 + int(motion[-1])
        packed_line = geometry_line + 6
        next_record = packed_line + 16
        geometry = lines[geometry_line].split()
        packed = lines[packed_line].split()
        BASE.require(int(lines[next_record - 1].split()[0]) == expected_mb and int(geometry[0]) == previous_length - 8 and
                     bytes.fromhex(motion[-3]) + bytes.fromhex(packed[0]) == cabac[:previous_length],
                     "private motion vector input differs from the verified CABAC prefix")
        lines[geometry_line] = " ".join((str(length - 8), *geometry[1:]))
        lines[packed_line] = " ".join((cabac[8:].hex(), *packed[1:]))
        cursor = next_record
    BASE.require(cursor == len(lines), "unexpected input after the third original P macroblock")
    extended.write_text("\n".join(lines) + "\n")
    return extended, cabac


def build(work, verilator, split_sources):
    top = split.toprow
    initial_entropy, initial_top = BASE.stage_entropy(BASE.SYNTAX / "pb_mb_type_replay_top.sv",
                                                      BASE.MVD / "sony_first_mvd_motion_tb.sv", work)
    initial_driver = BASE.stage_driver(BASE.MOTION / "avc_uhd_inter_first_predict_tb.cpp", work)
    p_entropy, p_top = top.stage_entropy(initial_entropy, work), top.stage_top(initial_top, work)
    p_driver = top.stage_driver(initial_driver, work)
    p_tail = top.stage_tail(split.RECON / "avc_cabac_inter_transform8_tail.sv", work)
    old_entropy, old_top = split.stage_entropy(p_entropy, work), split.stage_top(p_top, work)
    old_driver = split.stage_driver(p_driver, work)
    generated = {path.name: path for path in (old_entropy, old_top, old_driver, p_tail)}
    lookup = [SPLIT, split.NEXT, split.RECON, BASE.MVD, BASE.MOTION, BASE.SYNTAX, BASE.SYNTAX / "native_first",
              BASE.AVC, BASE.AVC / "residual", BASE.row.CABAC]
    references = []
    for name, expected in split_sources.items():
        paths = [generated[name]] if name in generated else [folder / name for folder in lookup if (folder / name).is_file()]
        BASE.require(len(paths) == 1 and BASE.digest(paths[0]) == expected, f"sealed split replay source differs: {name}")
        references.append(paths[0])
    sources = [stage_top(old_top, work), stage_driver(old_driver, work), HERE / "avc_uhd_inter_partition_qpel_predict.sv"]
    sources.extend(path for path in references if path not in (old_top, old_driver) and path.suffix != ".svh" and
                   path.name != "avc_uhd_inter_first_predict.sv")
    lint = work / "lint.vlt"
    lint.write_text('`verilator_config\nlint_off -rule WIDTH -file "*/avc_uhd_dc_transform.sv"\n')
    env = runpy.run_path(str(BASE.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (work / "rtl-build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1",
                        "--Mdir", work / "obj", "--top-module", VIDEO_TOP, f"-I{BASE.row.CABAC}", lint, *sources],
                       env=env(verilator), stdout=output, stderr=subprocess.STDOUT, check=True, timeout=240)
    sources.extend(path for path in references if path.suffix == ".svh")
    return work / "obj" / f"V{VIDEO_TOP}", {path.name: BASE.digest(path) for path in sources}


def edge_tests(work, verilator, reference):
    model = split.software_motion
    raw = reference.read_bytes()
    surfaces = []
    begin = 0
    for width, height in model.DIMENSIONS:
        surfaces.append(raw[begin:begin + width*height])
        begin += width * height
    vectors = work / "private-qpel-edge-vectors.txt"
    with vectors.open("x") as output:
        for origin_x, origin_y, direction in ((0, 0, -1), (3824, 2144, 1)):
            for fx in range(4):
                for fy in range(4):
                    motion = ((direction * 24 + fx, direction * 20 + fy),
                              (direction * 20 + 3 - fx, direction * 24 + 3 - fy))
                    pixels = bytearray()
                    for plane, (width, height) in enumerate(model.DIMENSIONS):
                        sampler, size, units = (model.luma, 16, 4) if plane == 0 else (model.chroma, 8, 8)
                        shift_x, shift_y = origin_x * size // 16, origin_y * size // 16
                        for y in range(size):
                            for x in range(size):
                                mv_x, mv_y = motion[x // (size // 2)]
                                pixels.append(sampler(surfaces[plane], width, height, (shift_x + x)*units + mv_x,
                                                      (shift_y + y)*units + mv_y))
                    print(origin_x, origin_y, *motion[0], *motion[1], pixels.hex(), file=output)
    rtl = HERE / "avc_uhd_inter_partition_qpel_predict.sv"
    driver = HERE / "qpel_edge_tb.cpp"
    env = runpy.run_path(str(BASE.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (work / "edge-build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-j", "1", "--Mdir", work / "edge-obj",
                        "--top-module", rtl.stem, rtl, driver], env=env(verilator), stdout=output,
                       stderr=subprocess.STDOUT, check=True, timeout=160)
    executable = work / "edge-obj" / f"V{rtl.stem}"
    observations = []
    for gap in (0, 3):
        output = subprocess.check_output([executable, reference, vectors, str(gap)], text=True, timeout=45)
        (work / f"edge-gaps-{gap}.log").write_text(output)
        count, pixels, reads, edges, req_stalls, out_stalls = map(int, output.split())
        BASE.require((count, pixels) == (32, 12288) and 0 < edges < reads and
                     (bool(req_stalls and out_stalls) if gap else not (req_stalls or out_stalls)),
                     "incomplete directed prediction or stall coverage")
        observations.append({"configured_gap_cycles": gap, "macroblocks_matched": count, "prediction_pixels_matched": pixels,
                             "reference_fetches": reads, "frame_edge_fetches": edges,
                             "request_stall_cycles": req_stalls, "output_stall_cycles": out_stalls})
    return {"luma_phase_pairs_tested": 16, "tested_frame_corners": ["top-left", "bottom-right"],
            "standalone_driver_sha256": BASE.digest(driver), "observations": observations}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "verified_split_work", "fixture", "reference"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    work = args.work
    work.mkdir(mode=0o700, parents=True)
    prior = json.loads(SEALED.read_text())
    first = json.loads(split.toprow.SEALED.read_text())
    manifest_file = args.fixture / "packet_manifest.json"
    BASE.require(BASE.digest(args.verified_split_work / SEALED.name) == BASE.digest(SEALED) and
                 BASE.digest(manifest_file) == first["packet_manifest_sha256"] and
                 BASE.digest(args.reference) == first["native_reference_i420_sha256"], "expected verified original split inputs")
    manifest = json.loads(manifest_file.read_text())
    vectors, cabac = extend_vectors(work, args.verified_split_work / "private-p-split-vectors.txt", args.fixture, manifest, prior)
    verilator = Path(shutil.which(args.verilator) or args.verilator).absolute()
    executable, compiled = build(work, verilator, prior["compiled_sources_sha256"])
    runs = []
    for gap in (0, 3):
        output = subprocess.check_output([executable, args.reference, vectors, str(gap)], text=True, timeout=40)
        (work / f"gaps-{gap}.log").write_text(output)
        results = []
        for line in output.splitlines():
            au, x, pixels, mvd_commits, reads, clamps, tail_commits, *stalls = map(int, line.split())
            BASE.require((au, pixels, reads, clamps) == (3, 384, (384, 9728, 7424)[x], 0) and
                         mvd_commits == len(prior["stock_source_references"][x]["stock_mvd_context_commits"]) and
                         (all(stalls) if gap else not any(stalls)), "unexpected live quarter-pel replay statistics")
            results.append({"macroblock_x": x, "prediction_pixels_matched": pixels, "reconstructed_pixels_matched": pixels,
                            "reference_fetch_coordinates_matched": reads, "residual_blocks_matched": 14,
                            "mvd_context_commits": mvd_commits, "header_and_residual_context_commits": tail_commits,
                            "stall_cycles": dict(zip(("header", "residual_block", "terminate", "reconstruction"), stalls, strict=True))})
        BASE.require([result["macroblock_x"] for result in results] == [0, 1, 2], "expected three reconstructed P macroblocks")
        runs.append({"configured_gap_cycles": gap, "macroblocks": results})
    output = work / "sony-p-split-qpel-reconstruction.json"
    output.write_text(json.dumps({
        "scope": "Three consecutive original Sony AU3 P macroblocks including both 8x16 quarter-pel partitions",
        "physical_hardware": False, "checkpoint_seeded": False, "single_slice_start_per_schedule": True,
        "sealed_split_motion_receipt_sha256": BASE.digest(SEALED), "cabac_window_byte_count": len(cabac),
        "cabac_window_sha256": sha256(cabac).hexdigest(), "compiled_sources_sha256": compiled,
        "quarter_luma_partitions": prior["stock_source_references"][2]["split_partitions"],
        "stock_source_checkpoints": [case["stock_cabac_checkpoints"] for case in prior["stock_source_references"]],
        "mb2_stock_prediction_plane_sha256": prior["stock_source_references"][2]["stock_prediction_plane_sha256"],
        "mb2_stock_reconstruction_plane_sha256": prior["stock_source_references"][2]["stock_reconstruction_plane_sha256"],
        "observations": runs, "directed_prediction": edge_tests(work, verilator, args.reference),
    }, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
