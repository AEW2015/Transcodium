#!/usr/bin/env python3
"""Stage the q118 retention profile from the corrected 128 KiB progressive P1 deck."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from capture_p1_q118_oracle import CHROMA_FREQUENCIES, LUMA_FREQUENCIES, QINDEX, WRITER_SHA256, camera_packets
from profile_stripe_tiles import fast_binary_range_writer
from replay_wide_av1_transport import CAPACITY, digest, replace
from run_stripe_quality import QUANTIZER_SITES
from stage_p1_wide_av1 import (P1, PROGRESSIVE_WIDE_CAPS, TILE_CAPACITY, linux_sources, original_packets,
                               package_firmware, paired_sources, sha, write_profile)


PARENT = "6aa0d188af20c032b763c2ec5bcbcc988a2271e47b22ecd27c473abbfa3c88cc"
PARENT_MODEL_PREPARATION = "416eedae6e24c489e52709623ee36c687f7bd55b42f8d727bc7bbf0c262826a3"
PARENT_FIT_PREPARATION = "4ad0471b5b39019eccca73d4db39a795a749c8803c166f90c91888523dde55ab"
Q118_CAPS = (CAPACITY // 1024 << 16) | 3
FIRMWARE = "prores-lt-av1-q118-wide-6.hwp"
STRIPE = "codec-rtl/p1-stripe"


def checked_camera_oracle(directory, packets):
    receipt_path = directory / "oracle.json"
    receipt = json.loads(receipt_path.read_text())
    p1 = json.loads((P1 / "p1-stripe-native-replay.json").read_text())
    expected_profile = (6, QINDEX, LUMA_FREQUENCIES, CHROMA_FREQUENCIES, WRITER_SHA256, p1["expected_hd_nv12_sha256"])
    recorded_profile = tuple(receipt[key] for key in ("frames", "qindex", "luma_frequency_window", "chroma_frequency_window",
                                                      "combined_range_writer_sha256", "scaler_nv12_sha256"))
    if recorded_profile != expected_profile:
        raise ValueError("expected the source-pinned q118 profile and six original P1 scaler surfaces")
    source = original_packets(packets)
    if [sha(packet) for packet in source] != receipt["submitted_prores_packet_sha256"]:
        raise ValueError("q118 oracle receipt lists a different original Blackmagic packet group")
    av1 = (directory / "camera-q118.obu").read_bytes()
    lengths = [row["bytes"] for row in receipt["encoded_oracle_packets"]]
    if (sha(av1) != receipt["camera_obu_sha256"] or any(not 0 < length <= CAPACITY for length in lengths) or
            camera_packets(av1, lengths) != receipt["encoded_oracle_packets"]):
        raise ValueError("q118 oracle bytes differ from the pinned receipt")
    decodes = receipt["stock_decoded_i420_sha256"]
    if set(decodes) != {"libdav1d", "libaom-av1"} or len(set(decodes.values())) != 1:
        raise ValueError("expected the independent q118 software decode match")
    output = []
    offset = 0
    for length in lengths:
        output.append(av1[offset:offset + length])
        offset += length
    return package_firmware(source, output), receipt, digest(receipt_path)


def tuned_sources(project, oracle):
    rtl = {}
    for name, count in QUANTIZER_SITES.items():
        path = f"{STRIPE}/{name}"
        text = replace((project / path).read_text(), "8'd120", f"8'd{QINDEX}", count=count)
        if name == "av1_camera_overlap_plane.sv":
            text = replace(text, "CHROMA ? 6'd10 : 6'd20", f"CHROMA ? 6'd{CHROMA_FREQUENCIES} : 6'd{LUMA_FREQUENCIES}")
        if name != "av1_camera_buffered_frame.sv" and sha(text.encode()) != oracle["staged_source_sha256"][name]:
            raise ValueError(f"{name} differs from the verified standalone q118 model")
        rtl[path] = text.encode()
    writer = "codec-rtl/av1_tile_range_writer.sv"
    with TemporaryDirectory(prefix="p1-q118-writer-") as temporary:
        staged = fast_binary_range_writer(project / writer, Path(temporary), skip_zero_shift=True)
        if digest(staged) != WRITER_SHA256:
            raise ValueError("the combined range writer differs from the tested candidate")
        rtl[writer] = staged.read_bytes()
    c2h = "prepared/native_dma/hawkeye_dma_c2h_top.sv"
    rtl[c2h] = replace((project / c2h).read_text(), f"CAPS: bar_readdata = 32'h{PROGRESSIVE_WIDE_CAPS:08x};",
                       f"CAPS: bar_readdata = 32'h{Q118_CAPS:08x};").encode()
    return rtl


def stage(control, packets, oracle_directory, output):
    parent, prep, verify = paired_sources(control)
    if (parent != PARENT or digest(control / "model-project/preparation.json") != PARENT_MODEL_PREPARATION or
            digest(control / "fit-project/preparation.json") != PARENT_FIT_PREPARATION):
        raise ValueError("expected the corrected 6aa0 q120 progressive wide fit and model decks")
    manifest = json.loads((control / "profile.json").read_text())
    if manifest["linux_profile"].get("keyframe_policy") != "all-intra":
        raise ValueError("the parent must use the corrected all-intra scheduler")
    firmware, oracle, oracle_sha = checked_camera_oracle(oracle_directory, packets)
    rtl = tuned_sources(control / "fit-project", oracle)
    host = linux_sources(firmware, Q118_CAPS, FIRMWARE)
    identity = {"parent": parent, "scope": "P1 q118 paired 128 KiB slot and Linux ABI", "packet_capacity_bytes": CAPACITY,
                "tile_capacity_bytes": TILE_CAPACITY, "c2h_caps": Q118_CAPS,
                "codec_profile": {"qindex": QINDEX, "luma_frequency_window": LUMA_FREQUENCIES,
                                  "chroma_frequency_window": CHROMA_FREQUENCIES, "range_writer_sha256": WRITER_SHA256},
                "oracle_receipt_sha256": oracle_sha,
                "rtl_changes_sha256": {name: sha(data) for name, data in rtl.items()},
                "linux_source_sha256": {name: sha(data) for name, data in host.items()},
                "firmware": {"name": FIRMWARE, "sha256": sha(firmware), "bytes": len(firmware)}}
    return write_profile(control, output, prep, verify, identity, rtl, host, firmware)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("corrected_wide_parent", "original_packets", "q118_oracle_directory", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    args = parser.parse_args()
    if args.output.exists():
        parser.error("the output directory must be new")
    print(stage(args.corrected_wide_parent, args.original_packets, args.q118_oracle_directory, args.output)["base_id"])


if __name__ == "__main__":
    main()
