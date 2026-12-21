#!/usr/bin/env python3
"""Prepare the matched first-picture q116 AV1 oracle for the eight-tap board model."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
import subprocess

from capture_p1_q118_oracle import camera_packets, decoded_digest
from replay_q116_shards import checked_rows
from stage_p1_wide_av1 import canonical, paired_sources, sha
from stage_q116_eight_tap import FILTER_PROOF, LOCAL_FENCES_MODEL, PARENT
from stage_q116_level41_high import checked_sequence_header, verify_headers
from test_prores_luma_column_raster import digest


Y_UHD, Y_1080 = 3840 * 2160, 1920 * 1080
NV12_1080 = 3 * Y_1080 // 2
ENCODER_SHA = "132970e90058841aed794dfa5ec918db47f13d02dded376354fb43c79472775a"
ENCODER_PROOF_SHA = "95d609a659c7fb8a165b5441ce2da1842ff9c1295867ca394a8b25c6ae636293"
LOCAL_FENCES_ENCODER_SHA = "92928891d3f4e2e6d61ca987b0a70e945f6036a2d671a6497071a27c211ef618"


def capture(args):
    base, _, _ = paired_sources(args.deck)
    profile = json.loads((args.deck / "profile.json").read_text())
    identity = profile["source_identity"]
    if sha(canonical(identity)) != base or not identity.get("av1_oracle_requires_filtered_surface"):
        raise ValueError("expected the staged q116 eight-tap model deck")
    parent = identity["parent"]
    if parent == PARENT:
        encoder_sha, encoder_proof_sha = ENCODER_SHA, ENCODER_PROOF_SHA
    else:
        control = json.loads(LOCAL_FENCES_MODEL.read_bytes())
        if (parent != control["base_id"] or not checked_sequence_header(identity) or
                identity["eight_tap_reference_receipts_sha256"].get(LOCAL_FENCES_MODEL.name) != digest(LOCAL_FENCES_MODEL)):
            raise ValueError("expected the sealed q116 local-fence encoder parent and Level 4.1 header")
        encoder_sha, encoder_proof_sha = LOCAL_FENCES_ENCODER_SHA, control["mixer_result_sha256"]
    if digest(args.encoder) != encoder_sha or digest(args.encoder_proof) != encoder_proof_sha:
        raise ValueError("expected the verified q116 packet encoder and matching mixer receipt")
    encoder_result = json.loads(args.encoder_proof.read_text())
    if encoder_result["candidate_base_id"] != parent:
        raise ValueError("packet encoder is not from the sealed q116 control")
    filter_result = json.loads(FILTER_PROOF.read_text())
    packet, reference = args.fixture / "private-first.icpf", args.fixture / "private-reference.yuv"
    if digest(reference) != filter_result["fixed_point_reference_sha256"] or digest(packet) != filter_result["first_packet_sha256"]:
        raise ValueError("input media does not match the verified original packet and independent fixed-point frame")

    args.output.mkdir(mode=0o700)
    reference_data = reference.read_bytes()
    surface = args.output / "private-oracle-input.nv12"
    surface.write_bytes(reference_data[Y_UHD + NV12_1080:] + reference_data[Y_UHD + Y_1080:Y_UHD + NV12_1080])
    if surface.stat().st_size != NV12_1080:
        raise ValueError("the assembled Q8 luma and box chroma do not form one NV12 picture")
    obu = args.output / "camera.av1.obu"
    with (args.output / "packets.log").open("xb") as trace:
        subprocess.run([args.encoder, surface, obu, "1", "38", "4"], cwd=args.deck / "model-project", stdout=trace,
                       stderr=subprocess.STDOUT, check=True, timeout=120)
    rows, tiles = checked_rows(args.output, 1, {"packet_capacity_bytes": identity["packet_capacity_bytes"],
                                                "tile_scratch_capacity_bytes": identity["tile_capacity_bytes"]})
    packets = camera_packets(obu.read_bytes(), [rows[0][1]], count=1)
    decoders = {name: decoded_digest(args.ffmpeg, name, obu, NV12_1080) for name in ("libdav1d", "libaom-av1")}
    if len(set(decoders.values())) != 1:
        raise ValueError("stock decoders disagree on the first filtered picture")
    headers = subprocess.run([args.ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "info", "-xerror", "-f", "obu",
                              "-i", obu, "-c", "copy", "-bsf:v", "trace_headers", "-f", "null", "-"],
                             stderr=subprocess.PIPE, text=True, check=True, timeout=60).stderr
    for field, expected in {"base_q_idx": "116", "frame_type": "0", "show_existing_frame": "0"}.items():
        if re.findall(rf"\b{field}\s+\d+\s+=\s+(\d+)", headers) != [expected]:
            raise ValueError(f"unexpected AV1 header {field}")
    if identity.get("av1_sequence_header"):
        verify_headers(args.ffmpeg, obu, 1)
    result = {"scope": "One original Blackmagic picture through the matched q116 AV1 encoder oracle", "physical": False,
              "board_top_run": False, "eight_tap_deck_id": base, "encoder_parent_id": parent,
              "encoder_sha256": encoder_sha, "encoder_mixer_receipt_sha256": encoder_proof_sha,
              "fixed_point_filter_receipt_sha256": digest(FILTER_PROOF), "source_clip_sha256": filter_result["clip_sha256"],
              "source_frame": 0, "source_time_base": "1/30000", "source_pts_dts_duration": [0, 0, 1001],
              "original_prores_sha256": digest(packet), "original_prores_bytes": packet.stat().st_size,
              "filtered_nv12_sha256": digest(surface), "codec_profile": identity["codec_profile"],
              "encoded_frames": packets, "tile_traces": tiles[0], "encoder_stripe_cycles": rows[0][3],
              "stock_decoded_i420_sha256": decoders}
    (args.output / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("deck", "fixture", "encoder", "encoder_proof", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    capture(parser.parse_args())
