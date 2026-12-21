#!/usr/bin/env python3
"""Replay the three native Sony opening pictures through eight writers and the scaler."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path
import shutil
import subprocess

from replay_i420_presentation import SOURCES as PRESENT_SOURCES
from replay_i420_scale import SCALED_BYTES
from replay_i420_store import FRAME_BYTES, HERE, digest


TOP = "avc_uhd_i420_slice_pipeline"
REFERENCE = HERE / "sony-i420-presentation.json"
SOURCES = (HERE / f"{TOP}.sv", HERE / "avc_uhd_i420_slice_writers.sv", HERE / "avc_uhd_i420_store.sv",
           HERE / "i420_slice_pipeline_tb.cpp", *(path for path in PRESENT_SOURCES if path.suffix == ".sv"))


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path, nargs=3, metavar="RTL_AU_I420", help="complete original AU0, AU1 and AU2")
    parser.add_argument("output", type=Path)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    reference = json.loads(REFERENCE.read_text())
    pictures = reference["surfaces"]
    if reference["decode_order"] != [0, 1, 2] or [p["native_au"] for p in pictures] != [1, 2, 0]:
        raise ValueError("expected the checked opening decode and display orders")
    work = args.output.resolve()
    work.mkdir(mode=0o700)
    manifest = work / "decode-order.tsv"
    with manifest.open("w") as metadata:
        for picture in sorted(pictures, key=lambda p: p["native_au"]):
            au = picture["native_au"]
            source = args.native[au]
            if (source.stat().st_size != FRAME_BYTES or picture["raster"]["origin"] != "rtl_i420_capture"
                    or digest(source) != picture["raster"]["sha256"]):
                raise ValueError(f"AU{au} differs from its checked original reconstruction")
            print(au, picture["presentation_index"], 128 + au, picture["pts"], picture["dts"],
                  picture["duration"], file=metadata)

    verilator = Path(shutil.which(args.verilator) or args.verilator).resolve(strict=True)
    env = run_path(str(HERE.parents[2] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (work / "build.log").open("wb") as log:
        subprocess.run([verilator, "--cc", "--exe", "--build", "-j", "1", "-Wall", "-Wno-UNUSEDSIGNAL",
                        "-Wno-PINCONNECTEMPTY", "--top-module", TOP, "--Mdir", work / "obj", *SOURCES],
                       env=env(verilator), stdout=log, stderr=subprocess.STDOUT, check=True)
    captures = [work / f"display-{i}.i420" for i in range(3)]
    with (work / "replay.log").open("w") as log:
        subprocess.run([work / "obj" / f"V{TOP}", manifest, *args.native, *captures],
                       stdout=log, stderr=subprocess.STDOUT, check=True)
    for picture, output in zip(pictures, captures, strict=True):
        if output.stat().st_size != SCALED_BYTES or digest(output) != picture["scaled_i420_sha256"]:
            raise ValueError(f"{output.name} differs from the independently verified RTL scaled picture")

    observations = {}
    for expected, line in zip(("middle-bid-error", "same-instance-retry"), (work / "replay.log").read_text().splitlines(),
                              strict=True):
        label, first, middle, last, writes, overlap, peak = line.split()
        a, b, c, written, concurrent, credits = map(int, (first, middle, last, writes, overlap, peak))
        if label != expected or not 0 < a < b < c or concurrent <= 0 or credits != 4:
            raise ValueError(f"unexpected native presentation coverage: {line}")
        if not (0 < written < FRAME_BYTES // 32 if label == "middle-bid-error" else written == FRAME_BYTES // 32):
            raise ValueError(f"unexpected middle-picture write accounting: {line}")
        observations[label] = {"retire_cycles": [a, b, c], "middle_surface_writes": written,
                               "write_beats_while_reads_pending": concurrent, "peak_pending_read_bursts": credits}
    result = {"scope": "Eight native slice writers, modeled shared Bank A and fenced Sony presentation scaler",
              "hardware_run": False, "presentation_reference_sha256": digest(REFERENCE),
              "pictures": pictures, "out_of_window_start_blocked": True, "live_slot_reuse_blocked": True,
              "failed_middle_surface_not_read": True, "observations": observations,
              "source_sha256": {path.name: digest(path) for path in (*SOURCES, Path(__file__))}}
    (work / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
