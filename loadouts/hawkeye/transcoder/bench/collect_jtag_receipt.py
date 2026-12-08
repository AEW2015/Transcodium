#!/usr/bin/env python3
"""Compile a timed receipt from an exact HawkEye JTAG capture and restoration."""

import argparse
import json
from pathlib import Path
import re
from statistics import mean

from farm_bar0_smoke import CODEC_FILES, digest, require


def collect(campaign, image, bundle, playlist=None):
    meta = json.loads((bundle / "manifest.json").read_text())
    shared = playlist or campaign
    log_path = shared / "campaign.log"
    transcript = log_path.read_text()
    route_log = transcript
    if playlist:
        name = re.escape(campaign.name)
        match = re.search(rf"^HAWKEYE_PLAYLIST_BEGIN {name}$.*?^HAWKEYE_PLAYLIST_EXACT {name}$",
                          transcript, re.M | re.S)
        require(match is not None, "playlist did not record a successful replay for this route")
        route_log = match[0]
    require("RESTORE_NATIVE_SRAM_LINK_PASS" in transcript and
            (shared / "farm-before.log").read_bytes() == (shared / "farm-after.log").read_bytes(),
            "SRAM and farm topology restoration must match")
    persona = meta["persona_id"]
    suffix = CODEC_FILES[persona][1]
    require(re.search(rf"^HAWKEYE_JTAG generation=1 persona={persona}\s", route_log, re.M),
            "board did not confirm the requested image identity")
    image_hash = digest(image)
    require(image_hash in route_log, "captured run does not match the supplied SOF")
    rows = [dict((key, int(value)) for key, value in re.findall(r"(\w+)=(\d+)", line))
            for line in re.findall(r"^HAWKEYE_JTAG_FRAME .*?$", route_log, re.M)]
    frames = meta["frames"]
    require(len(rows) == len(frames) and f"HAWKEYE_CODEC_JTAG_EXACT {len(frames)}" in route_log,
            "JTAG replay did not verify the complete fixture")
    for index, (row, frame) in enumerate(zip(rows, frames, strict=True)):
        capture = campaign / f"capture-{index}.{suffix}"
        require(index == row["sequence"] and row["bytes"] == frame["output_bytes"] and
                capture.stat().st_size == row["bytes"] and digest(capture) == frame["output_sha256"],
                f"JTAG output mismatch at {index}")
        if "keyframe" in frame:
            require(bool(row["keyframe"]) == frame["keyframe"], f"wrong keyframe flag at {index}")
    stages = ("upload_ms", "submit_to_fenced_status_ms", "download_ms")
    service = {key: {"minimum": min(row[key] for row in rows), "mean": round(mean(row[key] for row in rows), 4),
                     "maximum": max(row[key] for row in rows)} for key in stages}
    mean_service = mean(sum(row[key] for key in stages) for row in rows)
    timing_path = image.with_suffix(".sta.summary")
    timing_text = timing_path.read_text()
    worst_slack = {}
    for kind in ("Setup", "Hold"):
        slack = re.search(rf"^Type\s+: {kind} .*\nSlack\s+: ([-\d.]+)", timing_text, re.M)
        require(slack is not None, f"Quartus did not report worst {kind.lower()} slack")
        worst_slack[kind.lower()] = float(slack[1])
    return {"scope": "Sequential Virtual JTAG diagnostic. Timing boundaries are sampled at integer milliseconds.",
            "image_sha256": image_hash, "setup_hold_summary_sha256": digest(timing_path),
            "worst_routed_slack_ns": worst_slack,
            "campaign_sha256": digest(log_path), "manifest_sha256": digest(bundle / "manifest.json"),
            "persona_id": persona, "pictures_exact": len(rows), "encoded_bytes": sum(row["bytes"] for row in rows),
            "distinct_source_pictures": meta.get("distinct_source_pictures"), "output_size": meta.get("output_size"),
            "capture_sha256": meta["capture_sha256"], "matched_oracle_i420_sha256": meta["i420_sha256"],
            "latency": service, "serial_stage_fps": round(1000 / mean_service, 4) if mean_service else None,
            "restoration_verified": True, "frames": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("campaign", type=Path)
    parser.add_argument("image", type=Path)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--playlist", type=Path)
    args = parser.parse_args()
    print(json.dumps(collect(args.campaign, args.image, args.bundle, args.playlist), indent=2))


if __name__ == "__main__":
    main()
