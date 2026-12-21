#!/usr/bin/env python3
"""Compose the paired q116 Level 4.1 High image and its header-only camera oracle."""

from argparse import ArgumentParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from capture_p1_q118_oracle import camera_packets
from stage_p1_wide_av1 import DECKS, FORMAT, HERE, canonical, package_firmware, paired_sources, sha
from stage_p1_wide_av1 import verified_linux_inputs, write_profile
from stage_q116_level41_high import CONTROL, PREFIX_PROOF, header_metadata, retag_control_stream, sources


CONTROL_ORACLE = HERE / "p1-q116-camera-oracle.json"


def stage(control, control_six, control_six_model, output):
    base, preparations, verify = paired_sources(control)
    profile = json.loads((control / "profile.json").read_text())
    current = profile["source_identity"]
    if (base != CONTROL or profile["base_id"] != base or sha(canonical(current)) != base or
            profile["preparation_sha256"] != {kind: sha((control / kind / "preparation.json").read_bytes()) for kind in DECKS}):
        raise ValueError("expected the exact verified 5e2102db fit and model pair")
    changes = sources(control / "fit-project")
    proof = json.loads(PREFIX_PROOF.read_text())
    if (changes != sources(control / "model-project") or proof["parent_base_id"] != base or
            proof["direct_files_sha256"] != {name: sha(data) for name, data in changes.items()} or
            not all(clip["cadence_models"]["32"]["level_4_1_high"]["pass"] for clip in proof["clips"].values())):
        raise ValueError("the Level 4.1 High RTL differs from the checked prefix and cadence proof")

    before = control_six.read_bytes()
    before_receipt = control_six_model.read_bytes()
    original = json.loads(CONTROL_ORACLE.read_bytes())
    replay = json.loads(before_receipt)
    if (proof["control_six_model_receipt_sha256"] != sha(before_receipt) or proof["control_six_capture_sha256"] != sha(before) or
            sha(CONTROL_ORACLE.read_bytes()) != current["oracle_receipt_sha256"] or sha(before) != original["camera_obu_sha256"] or
            replay["base_id"] != base or replay["candidate_preparation_sha256"] != profile["preparation_sha256"]["model-project"] or
            replay["candidate_preparation_sha256"] != proof["control_model_preparation_sha256"] or
            replay["stock_decoder_i420_sha256"] != original["stock_decoded_i420_sha256"] or
            replay["submitted_packet_sha256"] != original["submitted_prores_packet_sha256"]):
        raise ValueError("the exact six-picture q116 camera capture or source provenance differs")
    packet_sizes = [row["bytes"] for row in original["encoded_oracle_packets"]]
    if camera_packets(before, packet_sizes) != original["encoded_oracle_packets"]:
        raise ValueError("the control camera oracle differs from the sealed packet digests")
    candidate = retag_control_stream(before, packet_sizes)
    new_capture_sha = sha(candidate)
    header = header_metadata(proof, new_capture_sha)
    oracle = {"scope": "Expected camera packet bytes after the proved sequence-header replacement",
              "physical_hardware": False, "parent_base_id": base, "prefix_overlay_id": proof["overlay_id"],
              "control_oracle_receipt_sha256": current["oracle_receipt_sha256"],
              "control_six_replay_sha256": sha(before_receipt), "qindex": 116, "frames": 6,
              "camera_obu_sha256": new_capture_sha, "encoded_oracle_packets": camera_packets(candidate, packet_sizes),
              "scaler_nv12_sha256": original["scaler_nv12_sha256"],
              "stock_decoded_i420_sha256": original["stock_decoded_i420_sha256"],
              "submitted_prores_packet_sha256": original["submitted_prores_packet_sha256"]}
    oracle_bytes = (json.dumps(oracle, indent=2) + "\n").encode()

    host, original_firmware = verified_linux_inputs(control, current)
    magic, *lengths = FORMAT.unpack_from(original_firmware)
    if magic != b"HWPFX001" or lengths[6:] != packet_sizes:
        raise ValueError("the original camera firmware differs from the sealed six packets")
    inputs, outputs = [], []
    cursor, offset = FORMAT.size, 0
    for index, (input_size, output_size) in enumerate(zip(lengths[:6], packet_sizes, strict=True)):
        packet = original_firmware[cursor:cursor + input_size]
        cursor += input_size
        output_end = offset + output_size
        if (sha(packet) != oracle["submitted_prores_packet_sha256"][index] or
                original_firmware[cursor:cursor + output_size] != before[offset:output_end]):
            raise ValueError(f"unexpected input or output in camera firmware packet {index}")
        inputs.append(packet)
        outputs.append(candidate[offset:output_end])
        cursor += output_size
        offset = output_end
    if cursor != len(original_firmware) or offset != len(candidate):
        raise ValueError("camera firmware packet extents do not cover the sealed capture")
    firmware = package_firmware(inputs, outputs)

    identity = {**current, "parent": base, "scope": "P1 q116 Level 4.1 High camera packet prefix",
                "av1_sequence_header": header, "oracle_receipt_sha256": sha(oracle_bytes),
                "firmware": {**current["firmware"], "sha256": sha(firmware), "bytes": len(firmware)},
                "rtl_changes_sha256": {**current["rtl_changes_sha256"], **proof["direct_files_sha256"]}}
    with TemporaryDirectory(prefix="p1-q116-level41-", dir=output.parent) as temporary:
        campaign = Path(temporary) / "campaign"
        campaign.mkdir()
        staged = write_profile(control, campaign / "paired", preparations, verify, identity, changes, host, firmware)
        oracles = campaign / "oracles"
        oracles.mkdir()
        (oracles / "camera-six.obu").write_bytes(candidate)
        (oracles / "camera-six.json").write_bytes(oracle_bytes)
        campaign.rename(output)
    return staged


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("control", "control_six", "control_six_model", "output"):
        parser.add_argument(name, type=lambda path: Path(path).resolve())
    args = parser.parse_args()
    if args.output.exists():
        parser.error("the output campaign must be new")
    print(stage(args.control, args.control_six, args.control_six_model, args.output)["base_id"])
