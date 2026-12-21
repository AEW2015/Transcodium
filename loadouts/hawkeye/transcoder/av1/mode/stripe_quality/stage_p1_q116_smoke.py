#!/usr/bin/env python3
"""Bind the measured q116 stripe codec to six original Blackmagic pictures."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from capture_p1_q118_oracle import COUNT, camera_packets, decoded_digest
from replay_wide_av1_transport import CAPACITY, digest
from run_stripe_quality import FRAME_BYTES
from stage_p1_q117_rtl import stage as overlay
from stage_p1_q118_av1 import Q118_CAPS
from stage_p1_wide_av1 import (HERE, P1, TILE_CAPACITY, linux_sources, original_packets, package_firmware,
                                paired_sources, sha, write_profile)


QINDEX = 116
FIRMWARE = "prores-lt-av1-q116-wide-6.hwp"
REFERENCE = HERE / "q116-hard-window-result.json"


def scaler_sha():
    return json.loads((P1 / "p1-stripe-native-replay.json").read_text())["expected_hd_nv12_sha256"]


def capture(packets, scaler, model, output, ffmpeg):
    trial = json.loads(REFERENCE.read_text())
    if digest(scaler) != scaler_sha() or scaler.stat().st_size != COUNT * FRAME_BYTES:
        raise ValueError("the q116 smoke needs the six original, verified scaler surfaces")
    if digest(model) != trial["q116_saved_model_sha256"]:
        raise ValueError("the q116 smoke needs the measured standalone stripe model")
    inputs = original_packets(packets)
    output.mkdir(mode=0o700)
    obu = output / "camera-q116.obu"
    with (output / "packets.log").open("wb") as log:
        subprocess.run([model, scaler, obu, str(COUNT), "38", "4"], stdout=log, stderr=subprocess.STDOUT, check=True)
    trace = (output / "packets.log").read_text().splitlines()
    rows = [tuple(map(int, line.split())) for line in trace if re.fullmatch(r"\d+(?: \d+)*", line)]
    tiles = [tuple(map(int, line.split()[1:4])) for line in trace if line.startswith("AV1_TILE_PROFILE ")]
    if ([row[0] for row in rows] != list(range(COUNT)) or any(not 0 < row[1] <= CAPACITY for row in rows)
            or len(tiles) != 2 * COUNT or any(not 0 < tile[2] <= TILE_CAPACITY for tile in tiles)):
        raise ValueError("the q116 smoke did not retire every packet and tile within the declared bounds")
    frames = camera_packets(obu.read_bytes(), [row[1] for row in rows])
    headers = subprocess.run([ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "info", "-xerror", "-f", "obu", "-i", obu,
                              "-map", "0:v:0", "-c", "copy", "-bsf:v", "trace_headers", "-f", "null", "-"],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=True).stdout
    (output / "headers.log").write_text(headers)
    if re.findall(r"\bbase_q_idx\s+\d+\s+=\s+(\d+)", headers) != [str(QINDEX)] * COUNT:
        raise ValueError("stock trace_headers did not find q116 on every picture")
    decoded = {decoder: decoded_digest(ffmpeg, decoder, obu, COUNT * FRAME_BYTES) for decoder in ("libdav1d", "libaom-av1")}
    if len(set(decoded.values())) != 1:
        raise ValueError("the two stock AV1 decoders disagree")
    record = {"scope": "q116 from six verified native Blackmagic scaler surfaces", "physical_hardware": False,
              "frames": COUNT, "qindex": QINDEX, "scaler_nv12_sha256": scaler_sha(),
              "model_executable_sha256": digest(model), "probe_receipt_sha256": trial["q116_probe_receipt_sha256"],
              "camera_obu_sha256": digest(obu), "submitted_prores_packet_sha256": [sha(data) for data in inputs],
              "encoded_oracle_packets": frames, "stock_decoded_i420_sha256": decoded,
              "worst_model_cycles": max(row[3] for row in rows), "peak_tile_bytes": max(tile[2] for tile in tiles)}
    (output / "oracle.json").write_text(json.dumps(record, indent=2) + "\n")


def stage(control, probe, packets, oracle, output):
    parent, prep, verify = paired_sources(control)
    source = original_packets(packets)
    receipt_path = oracle / "oracle.json"
    receipt = json.loads(receipt_path.read_text())
    lengths = [row["bytes"] for row in receipt["encoded_oracle_packets"]]
    obu = (oracle / "camera-q116.obu").read_bytes()
    if (receipt["qindex"] != QINDEX or receipt["frames"] != COUNT or receipt["scaler_nv12_sha256"] != scaler_sha()
            or receipt["model_executable_sha256"] != json.loads(REFERENCE.read_text())["q116_saved_model_sha256"]
            or receipt["probe_receipt_sha256"] != digest(probe)
            or receipt["submitted_prores_packet_sha256"] != [sha(packet) for packet in source]
            or receipt["camera_obu_sha256"] != sha(obu) or any(not 0 < size <= CAPACITY for size in lengths)
            or camera_packets(obu, lengths) != receipt["encoded_oracle_packets"]):
        raise ValueError("the q116 smoke oracle does not match the measured model and original source")
    offset, encoded = 0, []
    for size in lengths:
        encoded.append(obu[offset:offset + size])
        offset += size
    firmware = package_firmware(source, encoded)
    host = linux_sources(firmware, Q118_CAPS, FIRMWARE)
    with TemporaryDirectory(prefix="q116-native-overlay-") as temp:
        path = Path(temp) / "overlay"
        mapping = overlay(control, probe, path, QINDEX)["source_overlay"]
        changes = {name: (path / "rtl" / name).read_bytes() for name in mapping["updated_rtl_sha256"]}
    identity = {"scope": "Original-camera q116 P1 paired model and fit sources", "parent": parent,
                "codec_profile": mapping["codec_profile"], "oracle_receipt_sha256": digest(receipt_path),
                "c2h_caps": Q118_CAPS, "packet_capacity_bytes": CAPACITY, "tile_capacity_bytes": TILE_CAPACITY,
                "rtl_changes_sha256": mapping["updated_rtl_sha256"],
                "linux_source_sha256": {name: sha(data) for name, data in host.items()},
                "firmware": {"name": FIRMWARE, "bytes": len(firmware), "sha256": sha(firmware)}}
    return write_profile(control, output, prep, verify, identity, changes, host, firmware)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    simulate = actions.add_parser("capture")
    prepare = actions.add_parser("stage")
    for command, operands in ((simulate, ("packets", "scaler", "model", "output")),
                              (prepare, ("control", "probe", "packets", "oracle", "output"))):
        for name in operands:
            command.add_argument(name, type=lambda value: Path(value).resolve())
    simulate.add_argument("--ffmpeg", required=True, type=lambda value: Path(value).resolve())
    args = parser.parse_args()
    if args.action == "capture":
        capture(args.packets, args.scaler, args.model, args.output, args.ffmpeg)
    else:
        print(stage(args.control, args.probe, args.packets, args.oracle, args.output)["base_id"])
