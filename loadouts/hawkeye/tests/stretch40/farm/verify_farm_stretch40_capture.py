#!/usr/bin/env python3
"""Bind the archived 40 Hz capture to its retired farm transcript and routed image."""

import argparse
from functools import partial
import json
from pathlib import Path

import farm_stretch40_capture as farm
from generate_farm_stretch40_install import reviewed_artifacts, small_asset
import stretch40_protocol as protocol


def campaign_profile(profile):
    protocol.require(profile in protocol.PROFILES, "unknown 40 Hz fixture")
    command = ["/usr/bin/python3", "-IB", str(farm.INSTALL / "farm_stretch40_capture.py"), "--fixture", profile]
    return command, partial(farm.classify_transport, profile=profile)


def convert(sof, timing, firmware, path, log, profile, output, returncode):
    permit, _ = reviewed_artifacts(sof, timing)
    selected = protocol.PROFILES[profile]
    assets = protocol.firmware_assets(small_asset(firmware, selected["firmware_bytes"]), profile)
    capture = small_asset(path, selected["capture_bytes"])
    start, drained = protocol.capture_header(capture, profile)
    capture_hash = protocol.digest(capture)
    log_bytes = small_asset(log, 8 * 1024 * 1024)
    text = log_bytes.decode()
    require_pass = farm.classify_transport(text, returncode, permit["sof_sha256"], profile=profile) == "payload_pass"
    protocol.require(require_pass, "farm transcript lacks the matching non-quarantined cleanup and success markers")
    _, _, passed = farm.matching_records(text)
    exact = {**protocol.profile_identity(permit, profile), "start_ns": start, "drained_ns": drained,
             "capture_sha256": capture_hash}
    protocol.require(passed[0][1] == exact, "farm receipt differs from the exact archived capture and routed permit")
    protocol.validate_capture(capture, assets, profile)
    frames = [{"input_bytes": len(packet), "input_sha256": protocol.digest(packet),
               "output_bytes": len(oracle), "output_sha256": protocol.digest(oracle),
               "random_access": index % 3 == 0, "keyframe": index % 3 == 0}
              for index, (packet, oracle) in enumerate(assets)]
    header = {**exact, "transport": "pcie-dma", "scheduled_fps": protocol.FPS, "output_size": [1920, 1080],
              "persona_id": 1, "host_slots": 2, "release_clock": "CLOCK_MONOTONIC", "outstanding_at_drain": 0,
              "farm_log_sha256": protocol.digest(log_bytes)}
    output.mkdir(parents=True)
    with (output / "capture.obu").open("xb") as obu, (output / "trace.jsonl").open("x") as trace:
        trace.write(json.dumps(header, separators=(",", ":")) + "\n")
        for index, fixture, _, encoded, release, started, uploaded, submitted, fenced, done in protocol.capture_rows(
                capture, assets, profile):
            frame = frames[fixture]
            row = {"sequence": index, "fixture_index": fixture, "pts": index, "dts": index,
                   "input_bytes": frame["input_bytes"], "input_sha256": frame["input_sha256"],
                   "output_bytes": frame["output_bytes"], "output_sha256": frame["output_sha256"],
                   "scheduled_release_ns": release, "upload_started_ns": started, "uploaded_ns": uploaded,
                   "submitted_ns": submitted, "fenced_ns": fenced, "host_complete_ns": done}
            trace.write(json.dumps(row, separators=(",", ":")) + "\n")
            obu.write(encoded)
    (output / "manifest.json").write_text(json.dumps({"schema": 1, "persona_id": 1, "fixture": profile,
                                                      "frames": frames}, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sof", type=Path)
    parser.add_argument("timing_receipt", type=Path)
    parser.add_argument("firmware", type=Path)
    parser.add_argument("capture", type=Path)
    parser.add_argument("farm_log", type=Path)
    parser.add_argument("fixture", choices=protocol.PROFILES)
    parser.add_argument("output", type=Path)
    parser.add_argument("--transport-exit", type=int, required=True, help="recorded farm transport exit status")
    args = parser.parse_args()
    try:
        convert(args.sof, args.timing_receipt, args.firmware, args.capture, args.farm_log, args.fixture, args.output,
                args.transport_exit)
    except (KeyError, OSError, ValueError) as error:
        parser.error(str(error))
