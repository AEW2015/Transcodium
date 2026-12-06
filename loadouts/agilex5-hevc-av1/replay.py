"""Simulate the restricted Agilex 5 HEVC → scaler → AV1 loadout against a board capture."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import zlib


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
FIXTURES = ROOT / "benchmarks/agilex5/fixtures"
BOARD_RTL = ROOT / "boards/agilex5/quartus/v4/codec"


def check(actual, expected, detail):
    if actual != expected:
        raise ValueError(f"{detail}: expected {expected}, got {actual}")


def hash_bytes(data):
    return hashlib.sha256(data).hexdigest()


def source_oracle(ffmpeg, source, raw, frames):
    subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-xerror", "-threads", "1", "-c:v", "hevc",
                    "-f", "hevc", "-i", source, "-fps_mode", "passthrough", "-pix_fmt", "yuv420p",
                    "-f", "rawvideo", raw], check=True)
    size = 3840 * 2160 * 3 // 2
    with raw.open("rb") as decoded:
        for index, frame in enumerate(frames):
            picture = decoded.read(size)
            check(len(picture), size, f"HEVC frame {index} size")
            check(f"{zlib.crc32(picture):08x}", frame["input_i420_crc32"], f"HEVC frame {index} CRC32")
        check(decoded.read(1), b"", "end of HEVC output")


def verify_reconstruction(ffmpeg, capture, recon, frames):
    size = 1920 * 1080 * 3 // 2
    whole = hashlib.sha256()
    with recon.open("rb") as stream:
        for index, frame in enumerate(frames):
            picture = stream.read(size)
            check(hash_bytes(picture), frame["output_i420_sha256"], f"RTL AV1 reconstruction {index}")
            whole.update(picture)
        check(stream.read(1), b"", "end of RTL AV1 output")
    for decoder in ("libdav1d", "libaom-av1"):
        result = subprocess.check_output([
            ffmpeg, "-nostdin", "-v", "error", "-xerror", "-threads", "1", "-c:v", decoder, "-f", "obu",
            "-i", capture, "-fps_mode", "passthrough", "-pix_fmt", "yuv420p", "-c:v", "rawvideo",
            "-f", "hash", "-hash", "sha256", "pipe:1"], text=True)
        check(result.strip().lower(), "sha256=" + whole.hexdigest(), f"{decoder} reconstruction")
    return whole.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verilator", default=os.environ.get("VERILATOR", "verilator"))
    parser.add_argument("--ffmpeg", default=os.environ.get("FFMPEG", "ffmpeg"))
    parser.add_argument("--no-stalls", action="store_true", help="drive continuous input/output handshakes")
    parser.add_argument("--save-obu", type=Path, help="also save the verified elementary stream")
    args = parser.parse_args()
    manifest = json.loads((FIXTURES / "manifest.json").read_text())
    frames = manifest["frames"]
    source, board = FIXTURES / "spatial-15.hevc", FIXTURES / "spatial-15.obu"
    source_data, board_data = source.read_bytes(), board.read_bytes()
    check(hash_bytes(source_data), manifest["input_sha256"], source.name)
    check(hash_bytes(board_data), manifest["board_output_sha256"], board.name)
    with tempfile.TemporaryDirectory(prefix="transcodium-joined-") as folder:
        work = Path(folder)
        jobs, raw = work / "pictures.txt", work / "source.i420"
        capture, recon = work / "capture.obu", work / "reconstruction.i420"
        offset = 0
        with jobs.open("w") as out:
            for index, frame in enumerate(frames):
                length = frame["input_bytes"]
                check(hash_bytes(source_data[offset:offset + length]), frame["input_sha256"], f"HEVC AU {index}")
                # The fixture has five closed IDR/P/P GOPs. P pictures each read the committed surface.
                print(length, frame["output_bytes"], int(index % 3 != 0), file=out)
                offset += length
        check(offset, len(source_data), "HEVC playlist length")
        source_oracle(args.ffmpeg, source, raw, frames)
        # Use the exact shared board RTL for the parser, arithmetic tables and range writer.
        variant = HERE / "rtl"
        sources = sorted(variant.rglob("*.sv"))
        sources.extend(BOARD_RTL / name for name in ("hevc_annexb.sv", "av1_tile_range_writer.sv"))
        obj = work / "obj"
        subprocess.run([args.verilator, "--cc", "--exe", "--build", "-j", "2", "--top-module", "uhd_transcode",
                        "-GSPATIAL_CTU=1'b1", "-CFLAGS", "-std=c++17", "--Mdir", obj, f"-I{BOARD_RTL}",
                        *sources, HERE / "replay_tb.cpp"], check=True)
        subprocess.run([obj / "Vuhd_transcode", jobs, source, raw, capture, recon,
                        "nostall" if args.no_stalls else "stall"], check=True)
        simulated = capture.read_bytes()
        check(len(simulated), len(board_data), "AV1 capture length")
        if simulated != board_data:
            mismatch = next(i for i, pair in enumerate(zip(simulated, board_data)) if pair[0] != pair[1])
            raise ValueError(f"AV1 stream differs from board capture at byte {mismatch}")
        digest = verify_reconstruction(args.ffmpeg, capture, recon, frames)
        if args.save_obu:
            with args.save_obu.open("xb") as out:
                out.write(simulated)
        print(f"Matched {len(frames)} pictures and all {len(simulated)} board OBU bytes")
        print(f"AV1 {hash_bytes(simulated)}\nI420 {digest} (RTL, dav1d and libaom)")


if __name__ == "__main__":
    main()
