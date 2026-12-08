#!/usr/bin/env python3
"""Use the verified q118 stripe model to encode the original Blackmagic scaler surfaces."""

import argparse
from fractions import Fraction
import json
from pathlib import Path
import re
from runpy import run_path
import subprocess

import p1_q118_sixty as sixty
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


def checked_probe(path, *, sixty_pictures=False):
    profile = json.loads(path.read_text())
    if sixty_pictures:
        saved = json.loads((HERE / "q118-regular-interval-result.json").read_text())["candidate"]
        for name, expected in saved["staged_source_sha256"].items():
            if digest(path.parent / name) != expected:
                raise ValueError(f"the sixty-picture oracle model source differs at {name}")
    else:
        saved = json.loads((HERE / "q104-luma-retention-result.json").read_text())["q118_luma22_first_picture"]
    if profile != saved:
        raise ValueError("expected the source-pinned q118 first-picture model receipt")
    return profile


def camera_packets(data, lengths, *, count=COUNT):
    obus = run_path(str(AV1 / "scan/replay_lossy_range.py"))["obus"]
    frames = []
    offset = 0
    for length in lengths:
        packet = data[offset:offset + length]
        if len(packet) != length or [kind for kind, _, _ in obus(packet)] != [2, 1, 6]:
            raise ValueError("a fenced q118 packet is not a complete temporal-delimiter, sequence and frame group")
        frames.append({"bytes": length, "sha256": sha(packet)})
        offset += length
    if offset != len(data) or len(frames) != count:
        raise ValueError(f"fixture requires {count} complete q118 packet groups")
    return frames


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("model", "model_receipt", "camera_nv12", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", type=lambda value: Path(value).absolute(), required=True)
    parser.add_argument("--packets60", type=lambda value: Path(value).resolve(),
                        help="use the pinned 60-picture original Blackmagic packet directory")
    args = parser.parse_args()
    profile = checked_probe(args.model_receipt, sixty_pictures=args.packets60 is not None)
    p1 = json.loads((P1 / "p1-stripe-native-replay.json").read_text())
    scaler_digest = digest(args.camera_nv12)
    count, writer = COUNT, WRITER_SHA256
    expected_scaler = p1["expected_hd_nv12_sha256"]
    submitted = p1["submitted_packet_sha256"]
    source = {}
    if args.packets60:
        packets, timestamps = sixty.checked_inputs(args.packets60)
        count, writer, expected_scaler = sixty.COUNT, sixty.WRITER_SHA, sixty.SCALER_CAPTURE_SHA
        submitted = [packet["sha256"] for packet in packets]
        source = {"source_clip_sha256": sixty.SOURCE_CLIP_SHA,
                  "input_manifest_sha256": sixty.INPUT_MANIFEST_SHA, "source_timestamps": timestamps,
                  "source_time_base": "1/30000", "eligible_p1_base_id": sixty.BASE}
    if scaler_digest != expected_scaler or args.camera_nv12.stat().st_size != FRAME_BYTES * count:
        raise ValueError(f"expected the exact {count} original Blackmagic scaler surfaces")
    work = args.output
    work.mkdir(mode=0o700)
    obu = work / "camera-q118.obu"
    with (work / "packets.log").open("wb") as log:
        subprocess.run([args.model, args.camera_nv12, obu, str(count), "38", "4"],
                       stdout=log, stderr=subprocess.STDOUT, check=True)
    trace = work.joinpath("packets.log").read_text().splitlines()
    rows = [tuple(map(int, line.split())) for line in trace if re.fullmatch(r"\d+(?: \d+)*", line)]
    tiles = [tuple(map(int, line.split()[1:4])) for line in trace if line.startswith("AV1_TILE_PROFILE ")]
    if ([row[0] for row in rows] != list(range(count)) or any(not 0 < row[1] <= CAPACITY for row in rows) or
            len(tiles) != 2 * count or any(not 0 < tile[2] <= TILE_CAPACITY for tile in tiles)):
        raise ValueError(f"the model did not retire all {count} camera packets and both tiles within their bounds")
    frames = camera_packets(obu.read_bytes(), [row[1] for row in rows], count=count)
    if args.packets60:
        original = json.loads((HERE / "p1-q118-profile-result.json").read_text())["oracle"]
        if frames[:COUNT] != original["encoded_oracle_packets"]:
            raise ValueError("the sixty-picture oracle did not reproduce the six original q118 packets")
    headers = subprocess.run([args.ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "info", "-xerror", "-f", "obu", "-i", obu,
                              "-map", "0:v:0", "-c", "copy", "-bsf:v", "trace_headers", "-f", "null", "-"],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=True).stdout
    (work / "headers.log").write_text(headers)
    qindices = re.findall(r"\bbase_q_idx\s+\d+\s+=\s+(\d+)", headers)
    if qindices != [str(QINDEX)] * count:
        raise ValueError("the stock parser did not identify the required qindex on every camera packet")
    decodes = {codec: decoded_digest(args.ffmpeg, codec, obu, FRAME_BYTES * count) for codec in ("libaom-av1", "libdav1d")}
    if len(set(decodes.values())) != 1:
        raise ValueError("independent AV1 decoders disagree on the q118 camera oracle")
    result = {"scope": "Verified original Blackmagic P1 scaler surfaces through the standalone q118 stripe model",
              "physical_hardware": False, "frames": count, "fps": str(FPS), "qindex": QINDEX,
              "luma_frequency_window": LUMA_FREQUENCIES, "chroma_frequency_window": CHROMA_FREQUENCIES,
              "combined_range_writer_sha256": writer, "scaler_nv12_sha256": scaler_digest,
              "submitted_prores_packet_sha256": submitted,
              "model_receipt_sha256": digest(args.model_receipt), "model_executable_sha256": digest(args.model),
              "staged_source_sha256": profile["staged_source_sha256"], "camera_obu_sha256": digest(obu),
              "stock_decoded_i420_sha256": decodes, "encoded_oracle_packets": frames,
              "max_packet_bytes": max(row[1] for row in rows), "worst_model_cycles": max(row[3] for row in rows),
              "modeled_worst_fps_at_125_mhz": 125e6 / max(row[3] for row in rows)}
    result.update(source)
    result.update(score(args.ffmpeg, obu, args.camera_nv12, work, count, FPS))
    (work / "oracle.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
