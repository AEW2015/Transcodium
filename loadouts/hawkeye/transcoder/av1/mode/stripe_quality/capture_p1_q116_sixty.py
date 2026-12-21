#!/usr/bin/env python3
"""Extract the checked opening sixty AV1 pictures from the original q116 replay."""

from argparse import ArgumentParser
import json
from pathlib import Path

from capture_p1_q118_oracle import camera_packets, decoded_digest
import p1_q118_sixty as sixty
from replay_wide_av1_transport import HAWKEYE, digest
from score_captured_stripe import FRAME_BYTES
from stage_p1_wide_av1 import HERE, sha


def capture(packets, full_capture, output, ffmpeg):
    inputs, timestamps = sixty.checked_inputs(packets)
    full_receipt = HERE / "p1-q116-blackmagic-all135-quality.json"
    full = json.loads(full_receipt.read_text())
    scaler_receipt = HAWKEYE.parents[1] / full["original_scaler_receipt"]
    if digest(scaler_receipt) != full["original_scaler_receipt_sha256"]:
        raise ValueError("the full q116 replay must use the verified Blackmagic scaler capture")
    scaler = json.loads(scaler_receipt.read_text())
    if (full["qindex"] != 116 or full["original_clip_sha256"] != sixty.SOURCE_CLIP_SHA
            or full["source_sha256"] != scaler["rtl_1080p_nv12_sha256"]
            or scaler["first_sixty_rtl_capture_sha256"] != sixty.SCALER_CAPTURE_SHA
            or digest(full_capture) != full["encoded_sha256"]):
        raise ValueError("the full q116 capture differs from the exact original camera replay")
    sizes = [row["bytes"] for row in full["packets"][:sixty.COUNT]]
    with full_capture.open("rb") as stream:
        prefix = stream.read(sum(sizes))
    frames = camera_packets(prefix, sizes, count=sixty.COUNT)
    opening = json.loads((HERE / "p1-q116-camera-oracle.json").read_text())
    if frames[:len(opening["encoded_oracle_packets"])] != opening["encoded_oracle_packets"]:
        raise ValueError("the prefix must reproduce the six joined q116 decoder and scaler outputs")
    output.mkdir(mode=0o700)
    obu = output / "camera-q116-sixty.obu"
    obu.write_bytes(prefix)
    decoders = {codec: decoded_digest(ffmpeg, codec, obu, FRAME_BYTES * sixty.COUNT)
                for codec in ("libdav1d", "libaom-av1")}
    if len(set(decoders.values())) != 1:
        raise ValueError("the two independent decoders disagree on the sixty q116 pictures")
    board = json.loads((HERE / "p1-q116-camera-board-result.json").read_text())
    receipt = {"physical_hardware": False, "eligible_p1_base_id": board["base_id"], "qindex": 116,
               "frames": sixty.COUNT, "source_clip_sha256": sixty.SOURCE_CLIP_SHA,
               "source_time_base": "1/30000", "fps": "30000/1001", "source_timestamps": timestamps,
               "submitted_prores_packet_sha256": [row["sha256"] for row in inputs],
               "scaler_nv12_sha256": sixty.SCALER_CAPTURE_SHA, "model_receipt_sha256": digest(full_receipt),
               "camera_obu_sha256": sha(prefix), "encoded_oracle_packets": frames, "stock_decoded_i420_sha256": decoders}
    (output / "oracle.json").write_text(json.dumps(receipt, indent=2) + "\n")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("packets", "full_capture", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--ffmpeg", required=True)
    args = parser.parse_args()
    capture(args.packets, args.full_capture, args.output, args.ffmpeg)
