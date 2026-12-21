#!/usr/bin/env python3
"""Record unsuccessful fixed-route BAR0 replays from a restored playlist."""

import argparse
import json
from pathlib import Path
import re

from farm_bar0_smoke import CODEC_FILES, digest, require


def collect(playlist, entries):
    campaign = playlist / "campaign.log"
    transcript = campaign.read_text()
    require("RESTORE_NATIVE_SRAM_LINK_PASS" in transcript and
            (playlist / "farm-before.log").read_bytes() == (playlist / "farm-after.log").read_bytes(),
            "SRAM or farm restore did not verify")
    failed = []
    for entry in entries:
        route = entry["route"]
        if f"HAWKEYE_PLAYLIST_EXACT {route}" in transcript.splitlines():
            continue
        marker = re.escape(route)
        section = re.search(rf"^HAWKEYE_PLAYLIST_BEGIN {marker}$.*?^HAWKEYE_PLAYLIST_FAILED {marker} [^\n]*$",
                            transcript, re.M | re.S)
        require(section is not None, f"no failed replay marker for {route}")
        image = Path(entry["image"])
        checksum = digest(image)
        require(checksum in section[0], f"image does not match the replay for {route}")
        timing = image.with_suffix(".sta.summary")
        report = timing.read_text()
        slack = {}
        for kind in ("Setup", "Hold", "Recovery"):
            values = re.findall(rf"^Type\s+: {kind} '[^']+'\nSlack\s+: (-?\d+\.\d+)", report, re.M)
            slack[kind.lower()] = min(map(float, values))
        manifest = Path(entry["bundle"]) / "manifest.json"
        fixture = json.loads(manifest.read_text())
        persona = fixture["persona_id"]
        log = playlist / route / "farm-smoke.log"
        physical = log.read_text()
        require(re.search(rf"^generation=1 persona={persona}\s", physical, re.M), f"wrong boot identity for {route}")
        require("HARDWARE_RESTORED" in physical, f"BAR0 cleanup did not verify for {route}")
        exact = re.findall(r"^FRAME_EXACT (.*)$", physical, re.M)
        index = len(exact)
        require(index < len(fixture["frames"]), f"no unsuccessful picture for {route}")
        for source, captured in zip(fixture["frames"][:index], map(json.loads, exact), strict=True):
            require(source["output_sha256"] == captured["sha256"], f"exact prefix differs for {route}")
        first_bad = fixture["frames"][index]
        status = re.search(r"^HawkEye frame completed with status (0x[0-9a-f]+)$", physical, re.M)
        failed.append({
            "route": route,
            "persona_id": persona,
            "codec": dict(zip(("input", "output"), CODEC_FILES[persona], strict=True)),
            "image_sha256": checksum,
            "manifest_sha256": digest(manifest),
            "farm_smoke_log_sha256": digest(log),
            "timing_summary_sha256": digest(timing),
            "worst_slack_ns": slack,
            "pictures_exact": index,
            "first_unsuccessful_input": {"sequence": index, "sha256": first_bad["input_sha256"],
                                         "bytes": first_bad["input_bytes"]},
            "codec_status": status[1] if status else None,
            "sfp_check_passed": "INTEGRATED_SFP_CHECK_PASSED" in section[0],
        })
    return {"scope": "Unsuccessful Arria 10 diagnostic BAR0 playlist entries", "generation": 1,
            "restoration_verified": True, "campaign_log_sha256": digest(campaign), "attempts": failed}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("playlist", type=Path)
    parser.add_argument("spec", type=Path)
    args = parser.parse_args()
    print(json.dumps(collect(args.playlist, json.loads(args.spec.read_text())), indent=2))


if __name__ == "__main__":
    main()
