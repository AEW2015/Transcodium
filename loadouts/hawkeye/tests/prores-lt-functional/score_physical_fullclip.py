#!/usr/bin/env python3
"""Score the complete original Blackmagic clip from a verified native board capture."""

from argparse import ArgumentParser
from fractions import Fraction
import json
from pathlib import Path
import sys

from board_top import HELPER, HERE, require
from oracles import full_camera_scaler


def score_full_clip(receipt, encoded, reference, output, ffmpeg):
    digest = HELPER["digest"]
    record = json.loads(receipt.read_text())
    scaler = full_camera_scaler()
    frames = scaler["frames"]
    rate = Fraction(scaler["source_fps"])
    require(record.get("physical_hardware") is True and record.get("routed_timing_pass") is True
            and record.get("restored") is True
            and record.get("full_clip_exact") is True and record.get("transport") == "pcie-dma",
            "a verified physical PCIe DMA capture with completed restoration is required")
    require(record["completed_pictures"] == record["distinct_input_access_units"] ==
            record["independently_decoded_pictures"] == frames == 135,
            "the physical capture must contain all 135 distinct camera pictures exactly once")
    require(record["source_sha256"] == scaler["source_clip_sha256"] and
            record["source_time_base"] == scaler["source_time_base"], "the physical capture uses a different camera source")
    timings = record["replay_timestamp_map"]
    require([row["original_index"] for row in timings] == list(range(frames)) and
            [[row[key] for key in ("source_pts", "source_dts", "duration")] for row in timings] ==
            scaler["source_timestamps"], "the physical capture differs from the original presentation order")
    require(digest(encoded) == record["retained_group_sha256"], "elementary stream differs from verified DMA output")
    require(encoded.stat().st_size == record["c2h_payload_bytes"] == sum(row["output_bytes"] for row in timings),
            "encoded bytes differ from the full physical DMA ledger")
    reference_sha = digest(reference)
    require(reference_sha == scaler["reference_1080p_nv12_sha256"] == scaler["rtl_1080p_nv12_sha256"],
            "reference differs from the independently matched 1080p scaler surface")
    formats = {1: ("obu", "libdav1d"), 4: ("hevc", "hevc")}
    require(record["persona_id"] in formats, "unsupported full-clip codec persona")
    container, decoder = formats[record["persona_id"]]
    sys.path.insert(0, str(HERE.parents[1] / "transcoder/av1/mode/stripe_quality"))
    from score_captured_stripe import score

    output.mkdir(mode=0o700)
    quality = score(ffmpeg, encoded, reference, output, frames, rate, container=container, decoder=decoder)
    result = {"scope": "physical Arria 10 decode, downscale and encode with offline stock decode and VMAF",
              "physical_hardware": True, "physical_receipt_sha256": digest(receipt),
              "encoded_sha256": record["retained_group_sha256"], "reference_nv12_sha256": reference_sha,
              "ffmpeg_sha256": digest(ffmpeg),
              "source_sha256": scaler["source_clip_sha256"], "image_sha256": record["image_sha256"],
              "frames": frames, "presentation_fps": str(rate), "duration_seconds": float(frames / rate),
              "physical_dma_fps": record["measured_first_to_last_fps"],
              "h2c_prores_bytes": record["h2c_payload_bytes"], "c2h_encoded_bytes": record["c2h_payload_bytes"],
              "achieved_elementary_bits_per_second": float(encoded.stat().st_size * 8 * rate / frames),
              **quality}
    destination = output / "result.json"
    destination.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    print(destination)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("physical_receipt", "encoded", "reference_nv12", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", type=lambda value: Path(value).resolve(), required=True)
    args = parser.parse_args()
    score_full_clip(args.physical_receipt, args.encoded, args.reference_nv12, args.output, args.ffmpeg)
