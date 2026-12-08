#!/usr/bin/env python3
"""Replay generated prefixes and original software tiles through the RTL OBU join."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path
from struct import pack
import subprocess
from tempfile import TemporaryDirectory

from test_av1_camera_frame_prefix import camera_frames, encode_q120_reference


HERE = Path(__file__).resolve().parent
TOP = "av1_camera_prefix_obu_tb"
SOURCES = (HERE / "av1_camera_frame_prefix.sv", HERE.parent / "entropy/av1_two_tile_obu.sv", HERE / f"{TOP}.sv")


def split_frames(ffmpeg, source, obus):
    original = ((header, payload) for kind, header, payload in obus(source.read_bytes()) if kind == 6)
    for (fields, prefix), (header, payload) in zip(camera_frames(ffmpeg, source, obus), original, strict=True):
        delimiter = len(prefix)
        if len(payload) < delimiter + 4:
            raise ValueError("reference frame is missing its two tile payloads")
        tile0_size = int.from_bytes(payload[delimiter:delimiter + 2], "little") + 1
        start = delimiter + 2
        tile0, tile1 = payload[start:start + tile0_size], payload[start + tile0_size:]
        if tile0_size != len(tile0) or not 0 < len(tile1) <= 32768 or tile0_size > 32768 or len(header) + len(payload) > 65536:
            raise ValueError("reference tile lengths exceed the current HawkEye capacity")
        # Only traced field values, tile lengths and tile bytes enter the DUT.
        yield fields, tile0, tile1, header + payload


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--camera-obu", type=Path, action="append", default=[], help="two-tile Blackmagic camera software OBU capture")
    parser.add_argument("--scaler-i420", type=Path, help="Blackmagic P1 scaler surface for a fresh q120 software reference")
    parser.add_argument("--aomenc", type=Path, help="libaom 3.8.2 aomenc for the q120 reference")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--receipt", type=Path)
    args = parser.parse_args()
    if bool(args.scaler_i420) != bool(args.aomenc) or not (args.camera_obu or args.scaler_i420):
        parser.error("supply a camera OBU, a scaler surface and aomenc, or both")

    camera = run_path(str(HERE.parent / "scan/replay_lossy_range.py"))
    reports = []
    expected = bytearray()
    with TemporaryDirectory(prefix="hawkeye-av1-camera-prefix-obu-") as workspace:
        work = Path(workspace)
        sources = list(args.camera_obu)
        if args.scaler_i420:
            sources.append(encode_q120_reference(args.aomenc, args.scaler_i420, work, camera["PROFILE"]))
        fixture, output = work / "captured-tiles.bin", work / "joined-frame-obus.bin"
        with fixture.open("wb") as data:
            for source in sources:
                frames = list(split_frames(args.ffmpeg, source, camera["obus"]))
                if not frames:
                    raise ValueError("reference contains no matching camera frame OBUs")
                expected_for_source = b"".join(frame for _, _, _, frame in frames)
                reports.append({"capture_sha256": sha256(source.read_bytes()).hexdigest(), "frames": len(frames),
                                "base_qindices": sorted({fields[0] for fields, _, _, _ in frames}),
                                "exact_frame_obu_bytes": len(expected_for_source),
                                "frame_obus_sha256": sha256(expected_for_source).hexdigest()})
                for fields, tile0, tile1, frame in frames:
                    data.write(pack("<12B2H", *fields, len(tile0), len(tile1)))
                    data.write(tile0)
                    data.write(tile1)
                    expected.extend(frame)
        with (work / "compile.log").open("w") as log:
            completed = subprocess.run([args.verilator, "--cc", "--exe", "--build", "-j", "2", "-Wall", "-Wno-PINCONNECTEMPTY",
                                        "--top-module", TOP, "--Mdir", work / "obj", *SOURCES, HERE / f"{TOP}.cpp"],
                                       stdout=log, stderr=subprocess.STDOUT)
        if completed.returncode:
            raise SystemExit((work / "compile.log").read_text())
        pictures, stalls = map(int, subprocess.check_output([work / "obj" / f"V{TOP}", fixture, output], text=True).split())
        if pictures != sum(report["frames"] for report in reports) or output.read_bytes() != expected:
            raise ValueError("joined RTL bytes differ from the original frame OBUs")
    report = {"scope": "Generated AV1 prefix and supplied software tile bytes through the joined OBU path",
              "physical_hardware": False, "autonomous_entropy_or_mode_encoding": False,
              "rtl_sha256": {path.name: sha256(path.read_bytes()).hexdigest() for path in SOURCES},
              "frames": pictures, "exact_frame_obu_bytes": len(expected), "frame_obus_sha256": sha256(expected).hexdigest(),
              "output_stall_cycles": stalls, "sources": reports}
    text = json.dumps(report, indent=2) + "\n"
    if args.receipt:
        args.receipt.write_text(text)
    print(text, end="")


if __name__ == "__main__":
    main()
