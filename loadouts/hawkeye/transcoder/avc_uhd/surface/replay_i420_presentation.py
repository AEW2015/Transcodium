#!/usr/bin/env python3
"""Scale the native Sony opening surfaces in their original presentation order."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path
import shutil
import subprocess

from replay_i420_scale import OUTPUTS, SCALED_BYTES, SOURCES as SCALE_SOURCES
from replay_i420_store import FRAME_BYTES, HERE, digest


TOP = "avc_uhd_i420_present"
VERIFY = HERE.parent / "syntax/inter_first/b_au2_picture/verify_initial_surfaces.py"
SOURCES = (HERE.parent / "avc_uhd_display_order.sv", HERE / f"{TOP}.sv", HERE / "i420_present_tb.cpp",
           *(path for path in SCALE_SOURCES if path.suffix == ".sv"))


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("au0", "au1", "au2", "au2_proof", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--au0-rtl-proof", type=Path, help="new native I-picture receipt for the supplied RTL capture")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    timeline = run_path(str(VERIFY))["verify"](args)
    display = timeline["surfaces"]
    decode = sorted(display, key=lambda row: row["native_au"])
    if args.au0_rtl_proof:
        proof = json.loads(args.au0_rtl_proof.read_text())
        expected = decode[0]["raster"]["sha256"]
        if (proof["source_native_access_unit"] != 0 or proof["stock_i420_sha256"] != expected or
                proof["source_packet_manifest_sha256"] != timeline["packet_manifest_sha256"] or
                not any(row["reconstructed_i420_sha256"] == expected and row["matched_i420_samples"] == FRAME_BYTES
                        and row["source_asserted_terminate_bins"] == 8 for row in proof["observations"])):
            raise ValueError("the AU0 receipt does not bind a complete original native I picture")
        decode[0]["raster"] = {"origin": "rtl_i420_capture", "sha256": expected,
                              "proof_sha256": digest(args.au0_rtl_proof)}

    work = args.output
    work.mkdir(mode=0o700)
    manifest = work / "decode-order.tsv"
    with manifest.open("w") as output:
        for picture in decode:
            au = picture["native_au"]
            print(au, picture["presentation_index"], 128 + au, picture["pts"], picture["dts"], picture["duration"], file=output)
    verilator = Path(shutil.which(args.verilator) or args.verilator).resolve(strict=True)
    env = run_path(str(HERE.parents[2] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (work / "build.log").open("wb") as log:
        subprocess.run([verilator, "--cc", "--exe", "--build", "-j", "1", "-Wall", "-Wno-UNUSEDSIGNAL",
                        "-Wno-PINCONNECTEMPTY", "--top-module", TOP, "--Mdir", work / "obj", *SOURCES],
                       env=env(verilator), stdout=log, stderr=subprocess.STDOUT, check=True)
    captures = [work / f"display-{i}.i420" for i in range(len(display))]
    with (work / "test.log").open("w") as log:
        subprocess.run([work / "obj" / f"V{TOP}", manifest, args.au0, args.au1, args.au2, *captures], check=True,
                       stdout=log, stderr=subprocess.STDOUT)

    for picture, output in zip(display, captures, strict=True):
        if output.stat().st_size != SCALED_BYTES:
            raise ValueError(f"{output.name} is not a complete 1080p I420 surface")
        picture["scaled_i420_sha256"] = digest(output)
    if display[0]["scaled_i420_sha256"] != OUTPUTS["b"]:
        raise ValueError("the first displayed B picture differs from the independently checked RTL scaler")
    observations = {}
    for name, line in zip(("middle-write-fault", "display-order"), (work / "test.log").read_text().splitlines(), strict=True):
        label, *numbers = line.split()
        first, middle, third, peak = map(int, numbers)
        if label != name or not 0 < first < middle < third or peak != 4:
            raise ValueError(f"unexpected Sony display retirement: {line}")
        observations[name] = {"retire_cycles": [first, middle, third], "peak_pending_read_bursts": peak}
    result = {"scope": "Original Sony opening surfaces through live RTL presentation reorder and FPGA scaler",
              "hardware_run": False, "output_geometry": [1920, 1080], "decode_order": [0, 1, 2], **timeline,
              "duplicate_presentation_index_returned_its_slot": True, "failed_middle_write_triggered_no_read": True,
              "source_sha256": {path.name: digest(path) for path in (*SOURCES, VERIFY, Path(__file__))},
              "observations": observations}
    (work / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
