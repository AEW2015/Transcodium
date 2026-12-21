#!/usr/bin/env python3
"""Reconstruct original Sony B AU1 in one RTL instance and capture the UHD raster."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys

from stage_picture import HERE, RASTER, stage_driver


LATER_DIR = HERE.parent / "b_later_vcls"
sys.path.insert(0, str(LATER_DIR))
import test_sony_b_later_vcls as prior
from verify_sony_b_picture import DISPATCH, FIRST, PICTURE, THIRD, verify


BASE, THIRD_TEST = prior.BASE, prior.third
PLAN = (3840, 2160)
SAMPLES = PLAN[0] * PLAN[1] * 3 // 2


def build(args, seal):
    direct = THIRD_TEST.RECT.split.prior.direct
    verilator = Path(shutil.which(args.verilator) or args.verilator).resolve()
    lookup = [args.third_work, args.luma4_work, args.span_work, args.intra_work, args.dispatch_work, args.raster_work,
              args.grid_work, THIRD_TEST.P_STAGE, THIRD_TEST.prior.INTER / "intra_chroma", direct.RECON, direct.NEXT,
              BASE.MVD, BASE.MOTION, BASE.SYNTAX, BASE.SYNTAX / "native_first", BASE.SYNTAX / "intra8_two_edges",
              BASE.AVC, BASE.AVC / "residual", BASE.row.CABAC, THIRD_TEST.RECT.split.prior.QPEL,
              THIRD_TEST.RECT.split.prior.DIRECT_PROOF.parent]
    sources = {}
    for name, expected in seal["compiled_sources_sha256"].items():
        matches = [folder / name for folder in lookup if (folder / name).is_file() and BASE.digest(folder / name) == expected]
        BASE.require(matches, f"sealed B VCL source differs: {name}")
        sources[name] = matches[0]
    driver = stage_driver(sources.pop(f"{THIRD_TEST.TOP}.cpp"), sources.pop("b_intra_case.inc"),
                          sources.pop("b_intra_predict.inc"), args.work)
    lint = args.work / "lint.vlt"
    lint.write_text('`verilator_config\nlint_off -rule WIDTH -file "*/avc_uhd_dc_transform.sv"\n')
    env = runpy.run_path(str(BASE.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (args.work / "rtl-build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1", "--Mdir", args.work / "obj",
                        "--top-module", THIRD_TEST.TOP, f"-I{BASE.row.CABAC}", lint, driver,
                        *(path for path in sources.values() if path.suffix != ".svh")], env=env(verilator), stdout=output,
                       stderr=subprocess.STDOUT, check=True, timeout=240)
    sources = [*sources.values(), driver, lint, args.work / RASTER.name,
               args.work / "b_intra_case.inc", args.work / "b_intra_predict.inc"]
    return args.work / "obj" / f"V{THIRD_TEST.TOP}", {path.name: BASE.digest(path) for path in sources}


def stock_frame(ffmpeg, prefix, manifest):
    decoded = subprocess.check_output([ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-xerror", "-threads", "1",
                                       "-f", "h264", "-i", prefix, "-map", "0:v:0", "-fps_mode", "passthrough",
                                       "-c:v", "rawvideo", "-threads:v", "1", "-pix_fmt", "yuv420p", "-f", "rawvideo", "-"], timeout=90)
    presentation = sorted(range(4), key=lambda au: manifest["packets"][au]["display_index"])
    BASE.require(len(decoded) == len(presentation) * SAMPLES, "unexpected stock UHD raster count")
    index = presentation.index(prior.PICTURE.NATIVE_AU)
    return decoded[index * SAMPLES:(index + 1) * SAMPLES]


def verify_log(path, gap_index, earlier, later, source):
    slices = []
    for line in path.read_bytes().splitlines(keepends=True):
        if line.startswith(b"VCL_START "):
            slices.append([])
        BASE.require(slices, "received B output before the first original VCL start")
        slices[-1].append(line)
    BASE.require(len(slices) == 8, "one RTL instance did not reconstruct all eight B VCLs")
    first, dispatch, third = [proof["observations"][gap_index] for proof in earlier]
    first_two_logs = [b"".join(line for line in span if not line.startswith((b"VCL_START ", b"VCL_END ")))
                      for span in slices[:2]]
    BASE.require(sha256(first_two_logs[0]).hexdigest() == first["verilator_log_sha256"] and
                 sha256(b"".join(first_two_logs)).hexdigest() == dispatch["two_vcl_log_sha256"] and
                 sha256(b"".join(slices[2][1:])).hexdigest() == third["verilator_log_sha256"],
                 "same-instance assembly changed an exact sealed VCL 1–3 trace")
    for span, proof in zip(slices[3:], later, strict=True):
        BASE.require(sha256(b"".join(span)).hexdigest() == proof["observations"][gap_index]["verilator_log_sha256"],
                     f"same-instance assembly changed the exact sealed VCL {proof['slice_number']} trace")
    starts, ends = [], []
    for span, identity in zip(slices, source["slices"], strict=True):
        start = list(map(int, span[0].split()[1:]))
        marks = [list(map(int, line.split()[1:])) for line in span if line.startswith(b"VCL_END ")]
        length = identity["rbsp_bytes"] - identity["cabac_rbsp_byte_offset"]
        BASE.require(start == [identity["first_mb"], 0, identity["picture_first_mb_y"], 0, 0, 9, 510, identity["initial_cabac_offset"]] and
                     marks == [[identity["last_mb"], *identity["native_terminate"], length]],
                     f"original VCL {identity['slice_index'] + 1} start, arithmetic state or byte drain changed")
        starts.append(start)
        ends.extend(marks)
    return starts, ends


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "fixture", "prefix", "reference", "first_work", "dispatch_work", "third_work", "later_work", "grid_work",
                 "raster_work", "intra_work", "span_work", "luma4_work"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--gap", choices=(0, 3), type=int, action="append", dest="gaps")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    args.work.mkdir(mode=0o700, parents=True)
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    aggregate = verify(LATER_DIR)
    source = json.loads(PICTURE.read_text())
    reference = json.loads(THIRD_TEST.RECT.split.DIRECT.toprow.SEALED.read_text())
    BASE.require(BASE.digest(manifest_path) == aggregate["packet_manifest_sha256"] == reference["packet_manifest_sha256"] and
                 BASE.digest(args.prefix) == aggregate["native_prefix_sha256"] and
                 BASE.digest(args.reference) == reference["native_reference_i420_sha256"], "original B raster fixture changed")
    earlier = [json.loads(path.read_text()) for path in (FIRST, DISPATCH, THIRD)]
    later = [json.loads((LATER_DIR / f"sony-b-vcl-{ordinal}.json").read_text()) for ordinal in range(4, 9)]
    intra = args.intra_work / "private-b-native-intra-vector.txt"
    BASE.require(BASE.digest(intra) == THIRD_TEST.prior.INTRA_VECTOR_SHA256, "sealed embedded I_8x8 vector changed")
    vectors = [args.first_work / "private-b-raster-vectors.txt", args.dispatch_work / "private-b-second-vcl-vectors.txt",
               args.third_work / "private-b-intra-span-vectors.txt",
               *(args.later_work / f"vcl-{ordinal}/private-vectors.txt" for ordinal in range(4, 9))]
    vector_hashes = [BASE.digest(path) for path in vectors]
    BASE.require(vector_hashes[3:] == [item["vectors_sha256"] for item in later], "sealed later B vectors changed")
    stock = stock_frame(args.ffmpeg, args.prefix, manifest)
    executable, compiled = build(args, earlier[-1])
    observations = []
    for gap in args.gaps or (0, 3):
        log = args.work / f"gaps-{gap}.log"
        raster = args.work / f"sony-au1-gap-{gap}.i420"
        with log.open("x") as output:
            subprocess.run([executable, args.reference, str(gap), intra, raster, *vectors], stdout=output,
                           stderr=subprocess.STDOUT, check=True, timeout=5400)
        starts, ends = verify_log(log, int(bool(gap)), earlier, later, source)
        pixels = raster.read_bytes()
        BASE.require(len(pixels) == SAMPLES and pixels == stock, "native B reconstructed full raster differs from stock FFmpeg")
        y, c = PLAN[0] * PLAN[1], PLAN[0] * PLAN[1] // 4
        observation = {"gap_cycles": gap, "macroblocks": 32400, "reconstruction_samples": len(pixels),
                       "native_starts": starts, "native_terminates_and_bytes": ends,
                       "rasters_sha256": BASE.digest(raster), "planes_sha256": [sha256(p).hexdigest() for p in (pixels[:y], pixels[y:y+c], pixels[y+c:])],
                       "verilator_log_sha256": BASE.digest(log)}
        observations.append(observation)
        print(f"Gap {gap} assembled and matched {len(pixels)} B I420 samples", flush=True)
    packet = manifest["packets"][prior.PICTURE.NATIVE_AU]
    report = {"native_au": prior.PICTURE.NATIVE_AU, "presentation_index": packet["display_index"],
              "source_pts": packet["pts"], "source_dts": packet["dts"], "source_time_base": manifest["time_base"],
              "width": PLAN[0], "height": PLAN[1], "physical_hardware": False, "global_reset_between_vcl": False,
              "native_reference_sha256": reference["native_reference_i420_sha256"], "stock_i420_sha256": sha256(stock).hexdigest(),
              "packet_manifest_sha256": aggregate["packet_manifest_sha256"],
              "per_slice_proof_sha256": [item["proof_sha256"] for item in aggregate["slices"]],
              "replay_vectors_sha256": vector_hashes, "compiled_sources_sha256": compiled, "observations": observations}
    output = args.work / "sony-b-same-instance.json"
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
