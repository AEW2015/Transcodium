#!/usr/bin/env python3
"""Use the verified q118 stripe model to encode the original six P1 scaler surfaces."""

import argparse
from fractions import Fraction
import json
from pathlib import Path
import re
from runpy import run_path
import subprocess

from replay_wide_av1_transport import CAPACITY, digest
from run_stripe_quality import AV1, FRAME_BYTES
from score_captured_stripe import decoded_digest, score
from stage_p1_wide_av1 import HERE, P1, TILE_CAPACITY, sha


COUNT = 6
FPS = Fraction(30000, 1001)
QINDEX = 118
LUMA_FREQUENCIES = 22
CHROMA_FREQUENCIES = 10
WRITER_SHA256 = "726c9d9a103422d7c1a0d6222b5c7eece336e51b060b17d6bdfa806c38a63874"


def checked_probe(path):
    profile = json.loads(path.read_text())
    saved = json.loads((HERE / "q104-luma-retention-result.json").read_text())["q118_luma22_first_picture"]
    if profile != saved:
        raise ValueError("expected the source-pinned q118 first-picture model receipt")
    return profile


def camera_packets(data, lengths):
    obus = run_path(str(AV1 / "scan/replay_lossy_range.py"))["obus"]
    frames = []
    offset = 0
    for length in lengths:
        packet = data[offset:offset + length]
        if len(packet) != length or [kind for kind, _, _ in obus(packet)] != [2, 1, 6]:
            raise ValueError("a fenced q118 packet is not a complete temporal-delimiter, sequence and frame group")
        frames.append({"bytes": length, "sha256": sha(packet)})
        offset += length
    if offset != len(data) or len(frames) != COUNT:
        raise ValueError("fixture requires six complete q118 packet groups")
    return frames


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("model", "model_receipt", "camera_nv12", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", type=lambda value: Path(value).absolute(), required=True)
    args = parser.parse_args()
    profile = checked_probe(args.model_receipt)
    p1 = json.loads((P1 / "p1-stripe-native-replay.json").read_text())
    scaler_digest = digest(args.camera_nv12)
    if scaler_digest != p1["expected_hd_nv12_sha256"] or args.camera_nv12.stat().st_size != FRAME_BYTES * COUNT:
        raise ValueError("expected the exact six original Blackmagic P1 scaler surfaces")
    work = args.output
    work.mkdir(mode=0o700)
    obu = work / "camera-q118.obu"
    with (work / "packets.log").open("wb") as log:
        subprocess.run([args.model, args.camera_nv12, obu, str(COUNT), "38", "4"],
                       stdout=log, stderr=subprocess.STDOUT, check=True)
    trace = work.joinpath("packets.log").read_text().splitlines()
    rows = [tuple(map(int, line.split())) for line in trace if re.fullmatch(r"\d+(?: \d+)*", line)]
    tiles = [tuple(map(int, line.split()[1:4])) for line in trace if line.startswith("AV1_TILE_PROFILE ")]
    if ([row[0] for row in rows] != list(range(COUNT)) or any(not 0 < row[1] <= CAPACITY for row in rows) or
            len(tiles) != 2 * COUNT or any(not 0 < tile[2] <= TILE_CAPACITY for tile in tiles)):
        raise ValueError("the model did not retire all six camera packets and both tiles within their bounds")
    frames = camera_packets(obu.read_bytes(), [row[1] for row in rows])
    headers = subprocess.run([args.ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "info", "-xerror", "-f", "obu", "-i", obu,
                              "-map", "0:v:0", "-c", "copy", "-bsf:v", "trace_headers", "-f", "null", "-"],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=True).stdout
    (work / "headers.log").write_text(headers)
    qindices = re.findall(r"\bbase_q_idx\s+\d+\s+=\s+(\d+)", headers)
    if qindices != [str(QINDEX)] * COUNT:
        raise ValueError("the stock parser did not identify the required qindex on every camera packet")
    decodes = {codec: decoded_digest(args.ffmpeg, codec, obu, FRAME_BYTES * COUNT) for codec in ("libaom-av1", "libdav1d")}
    if len(set(decodes.values())) != 1:
        raise ValueError("independent AV1 decoders disagree on the q118 camera oracle")
    result = {"scope": "Verified original Blackmagic P1 scaler surfaces through the standalone q118 stripe model",
              "physical_hardware": False, "frames": COUNT, "fps": str(FPS), "qindex": QINDEX,
              "luma_frequency_window": LUMA_FREQUENCIES, "chroma_frequency_window": CHROMA_FREQUENCIES,
              "combined_range_writer_sha256": WRITER_SHA256, "scaler_nv12_sha256": scaler_digest,
              "submitted_prores_packet_sha256": p1["submitted_packet_sha256"],
              "model_receipt_sha256": digest(args.model_receipt), "model_executable_sha256": digest(args.model),
              "staged_source_sha256": profile["staged_source_sha256"], "camera_obu_sha256": digest(obu),
              "stock_decoded_i420_sha256": decodes, "encoded_oracle_packets": frames,
              "max_packet_bytes": max(row[1] for row in rows), "worst_model_cycles": max(row[3] for row in rows),
              "modeled_worst_fps_at_125_mhz": 125e6 / max(row[3] for row in rows)}
    result.update(score(args.ffmpeg, obu, args.camera_nv12, work, COUNT, FPS))
    (work / "oracle.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
