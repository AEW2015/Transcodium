#!/usr/bin/env python3
"""Validate duplex capture bytes and project exact observations to the shared paced trace."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import sys


HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1])]
from farm_duplex_capture import (BDF, INSPECT_PREFIXES, KERNEL_RELEASE, MODULE_BUILD_ID,
                                 MODULE_SHA256, classify_transport, transcript_outcome, transport_markers)

from paced_payload import (APPROVED_FIRMWARE, FPS, GROUP, HEADER, MAX_CAPTURE_BYTES,
                           MAX_SECONDS, PERIOD_NS, PICTURE, approved_group)


def verified_farm_receipt(log_path, timing_path, header, pictures, extent):
    timing_bytes = timing_path.read_bytes()
    timing = json.loads(timing_bytes)
    sof = timing["sof_sha256"]
    if timing["routed_timing_pass"] is not True or re.fullmatch("[0-9a-f]{64}", sof) is None:
        raise ValueError("reviewed routed timing evidence is required")
    log_bytes = log_path.read_bytes()
    log = log_bytes.decode()
    if classify_transport(log, 0, sof) != "payload_pass":
        raise ValueError("farm transcript lacks a safe, completed duplex run")
    lines, safe, passed = transport_markers(log)
    expected = {
        "bdf": BDF, "sof_sha256": sof, "kernel_release": KERNEL_RELEASE, "module_sha256": MODULE_SHA256,
        "module_build_id": MODULE_BUILD_ID, "firmware_sha256": APPROVED_FIRMWARE,
        "routed_timing_pass": True, "routed_timing_receipt_sha256": sha256(timing_bytes).hexdigest(),
        "seconds": pictures // FPS, "bytes": extent, "capture_sha256": header["capture_sha256"],
    }
    if passed[0][1] != expected or passed[0][1]["routed_timing_pass"] is not True:
        raise ValueError("farm cleanup or exact binary delivery lacks a matching receipt")
    kernel = [line for line in lines[:safe[0][0]] if any(marker in line for marker in INSPECT_PREFIXES)]
    if not transcript_outcome(kernel, BDF, extent, pictures // FPS)[2]:
        raise ValueError("farm transcript lacks the expected duplex kernel pass and terminal fence")
    return {**header, **expected, "farm_log_sha256": sha256(log_bytes).hexdigest()}


def convert(bundle, capture, output, transport, farm_log=None, timing_receipt=None):
    manifest, assets = approved_group(bundle)
    if not HEADER.size <= capture.stat().st_size <= MAX_CAPTURE_BYTES:
        raise ValueError("invalid paced capture extent")
    raw = memoryview(capture.read_bytes())
    magic, pictures, group, start, drained = HEADER.unpack_from(raw)
    if (magic != b"HWPTR001" or group != GROUP or not start
            or pictures < 3 * FPS or pictures > MAX_SECONDS * FPS or pictures % (3 * FPS)):
        raise ValueError("invalid paced capture header")
    header = {
        "scheduled_fps": FPS, "output_size": [1920, 1080], "persona_id": 1,
        "release_clock": "CLOCK_MONOTONIC", "start_ns": start, "drained_ns": drained,
        "outstanding_at_drain": 0, "transport": transport, "routed_timing_pass": False,
        "host_slots": 2, "capture_sha256": sha256(raw).hexdigest(), "firmware_sha256": APPROVED_FIRMWARE,
    }
    cursor = HEADER.size
    rows, encoded = [], []
    retired = [start, start]
    previous_done = start
    for sequence in range(pictures):
        index = sequence % GROUP
        parity = sequence & 1
        fixture = manifest["frames"][index]
        if cursor + PICTURE.size > len(raw):
            raise ValueError(f"truncated observation at picture {sequence}")
        tag, extent, uploaded, submitted, fenced, done = PICTURE.unpack_from(raw, cursor)
        cursor += PICTURE.size
        if tag != sequence or extent != fixture["output_bytes"] or cursor + extent > len(raw):
            raise ValueError(f"incorrect capture tag or extent at picture {sequence}")
        data = raw[cursor:cursor + extent]
        if data != assets[index][1]:
            raise ValueError(f"captured AV1 differs from the byte oracle at picture {sequence}")
        release = start + sequence * PERIOD_NS
        if (max(release, retired[parity]) > uploaded or not uploaded <= submitted <= fenced <= done
                or done <= previous_done):
            raise ValueError(f"invalid duplex stage boundaries at picture {sequence}")
        rows.append({
            "sequence": sequence, "fixture_index": index, "input_bytes": fixture["input_bytes"],
            "input_sha256": fixture["input_sha256"], "output_bytes": extent,
            "output_sha256": sha256(data).hexdigest(), "pts": sequence, "dts": sequence,
            "scheduled_release_ns": release, "uploaded_ns": uploaded, "submitted_ns": submitted,
            "fenced_ns": fenced, "host_complete_ns": done,
        })
        encoded.append(data)
        retired[parity] = done
        previous_done = done
        cursor += extent
    if cursor != len(raw) or drained < previous_done:
        raise ValueError("capture has trailing bytes or an invalid drain boundary")
    if (farm_log is None) != (timing_receipt is None):
        raise ValueError("farm log and routed timing receipt must be supplied together")
    if farm_log is not None:
        if transport != "pcie-dma" or pictures not in (3 * FPS, 600 * FPS):
            raise ValueError("farm trace requires one of the two fixed PCIe DMA profiles")
        header = verified_farm_receipt(farm_log, timing_receipt, header, pictures, len(raw))
    output.mkdir(parents=True)
    with (output / "trace.jsonl").open("x") as trace:
        for row in (header, *rows):
            trace.write(json.dumps(row, separators=(",", ":")) + "\n")
    with (output / "capture.obu").open("xb") as stream:
        stream.writelines(encoded)
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("capture", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--transport", choices=("pcie-dma", "mock"), required=True)
    parser.add_argument("--farm-log", type=Path)
    parser.add_argument("--timing-receipt", type=Path)
    args = parser.parse_args()
    try:
        convert(args.bundle, args.capture, args.output, args.transport, args.farm_log, args.timing_receipt)
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))
