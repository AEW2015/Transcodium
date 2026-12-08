#!/usr/bin/env python3
"""Verify the fixed HawkEye PR playlist and the restored hardware capture."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile

from farm_bar0_smoke import digest, require
from farm_pr_playlist import CHECKS, SEQUENCE


COMMAND = ("/usr/bin/python3", "-IB", "/root/hawkeye-pr-playlist/farm_pr_playlist.py")


def plan_for_image(plan_path, image):
    plan = json.loads(plan_path.read_text())
    require(plan["schema"] == plan["interface_version"] == 1 and plan["sof_sha256"] == digest(image),
            "the playlist does not bind the exact common SOF")
    require(plan["routed_base_timing_pass"] is True and plan["routed_persona_timing_pass"] is True and
            set(plan["persona_provenance"]) == {"1", "2", "10"}, "the whole playlist needs routed timing")
    require([(segment["persona"], segment["height"]) for segment in plan["segments"]] == list(SEQUENCE),
            "the fixed PR segment schedule differs")
    report = image.with_suffix(".sta.summary")
    require(digest(report) == plan["timing"]["summary_sha256"], "the base timing report differs from the staged plan")
    details = report.read_text()
    for kind in CHECKS:
        values = re.findall(rf"^Type\s+: {kind} '[^']+'\nSlack\s+: (-?\d+\.\d+)", details, re.M)
        require(values and min(map(float, values)) == plan["timing"]["slack_ns"][kind] >= 0,
                f"the common base fails routed {kind}")
        require(all(entry["timing"]["slack_ns"][kind] >= 0 for entry in plan["persona_provenance"].values()),
                f"a partial image fails routed {kind}")
    return plan


def replay(farm_ssh, output, plan):
    with (output / "pr-playlist.tar").open("xb") as capture, (output / "farm-pr-playlist.log").open("xb") as log:
        result = subprocess.run([*farm_ssh, "sudo", "-n", *COMMAND], stdout=capture, stderr=log, timeout=1580)
    text = (output / "farm-pr-playlist.log").read_text(errors="replace")
    records = [value for line in text.splitlines() if (value := line.removeprefix("HAWKEYE_PHYSICAL_PR_PLAYLIST_EXACT ")) != line]
    if result.returncode or len(records) != 1:
        return "farm_fail"
    try:
        receipt = json.loads(records[0])
    except ValueError:
        return "farm_fail"
    if (receipt == {"segments": len(SEQUENCE), "sof_sha256": plan["sof_sha256"]} and
            0 < (output / "pr-playlist.tar").stat().st_size <= 4 * 1024 * 1024):
        return "farm_pass"
    return "farm_fail"


def decode(encoded, decoder, ffmpeg):
    command = [ffmpeg, "-nostdin", "-v", "error", "-xerror", "-threads", "2", "-f", "obu", "-c:v", decoder,
               "-i", "-", "-pix_fmt", "yuv420p", "-c:v", "rawvideo", "-f", "rawvideo", "-"]
    return subprocess.check_output(command, input=encoded, timeout=60)


def collect(output, plan_path, image, ffmpeg=None):
    plan = plan_for_image(plan_path, image)
    ffmpeg = shutil.which(ffmpeg or os.environ.get("HAWKEYE_PR_FFMPEG", "ffmpeg"))
    require(ffmpeg is not None, "set HAWKEYE_PR_FFMPEG to FFmpeg with dav1d and libaom")
    decoder_tool = {"sha256": digest(Path(ffmpeg)),
                    "version": subprocess.check_output([ffmpeg, "-version"], text=True, timeout=15).splitlines()[0]}
    archive_path = output / "pr-playlist.tar"
    require(0 < archive_path.stat().st_size <= 4 * 1024 * 1024, "invalid archive extent")
    transcript = (output / "campaign.log").read_text()
    for expected in ("HAWKEYE_CODEC_BAR0_EXACT", "RESTORE_NATIVE_SRAM_LINK_PASS", "SI5338_ORIGINAL_PROFILE_RESTORED",
                     "SIMULTANEOUS_LINK_GOOD_SAMPLES 50/50"):
        require(expected in transcript.splitlines(), f"missing restored board transcript marker {expected}")
    require(plan["sof_sha256"] in transcript and (output / "farm-before.log").read_bytes() ==
            (output / "farm-after.log").read_bytes(), "the campaign did not restore the original farm state")
    names = ["playlist.json", *[f"segment-{index}.obu" for index in range(len(SEQUENCE))]]
    with tarfile.open(archive_path, "r:") as archive:
        entries = archive.getmembers()
        require([entry.name for entry in entries] == names and all(entry.isfile() for entry in entries),
                "unexpected or unsafe playlist archive entries")
        assets = {entry.name: archive.extractfile(entry).read() for entry in entries}
    report = json.loads(assets["playlist.json"])
    require((report["base_id"], report["sof_sha256"]) == (plan["base_id"], plan["sof_sha256"]) and
            len(report["segments"]) == len(SEQUENCE), "the archive does not match the board plan")
    previous = 0
    link = report["segments"][0]["pcie_link"]
    require(link["width"] == 8 and link["speed"].startswith("8.0 "), "unexpected HawkEye PCIe speed or width")
    for index, (expected, recorded) in enumerate(zip(plan["segments"], report["segments"], strict=True)):
        capture = assets[names[index + 1]]
        require((recorded["segment"], recorded["persona"], recorded["height"], recorded["generation"], recorded["capture"]) ==
                (index, expected["persona"], expected["height"], index + 1, names[index + 1]), "persona or generation mismatch")
        require(sha256(capture).hexdigest() == recorded["capture_sha256"] and
                previous < recorded["ready_ns"] <= recorded["drained_ns"], "bad segment extent or order")
        require(recorded["pcie_link"] == link, "the PCIe link differs between segments")
        previous = recorded["drained_ns"]
        for key, row in enumerate(recorded["frames"]):
            require((int(row["generation"]), int(row["sequence"]), int(row["keyframe"]), row["sha256"]) ==
                    (index + 1, key, int(expected["frames"][key]["keyframe"]), expected["frames"][key]["output"]["sha256"]),
                    "the captured frame identity or exactness differs")
        require(len(recorded["frames"]) == len(expected["frames"]) == 6, "incorrect segment picture count")
        part = expected["partial"]
        require((part is None and recorded["switch"] is None) or
                (part is not None and recorded["switch"]["partial_image_sha256"] == part["sha256"]), "unexpected partial image")
        chunks = []
        for frame in expected["frames"]:
            record = frame["output"]
            path = plan_path.parent / record["path"]
            require(digest(path) == record["sha256"], "local output oracle changed")
            chunks.append(path.read_bytes())
        require(capture == b"".join(chunks), "captured segment bytes differ from the local oracle")
        width = 2560 if expected["height"] == 1440 else 1920
        hashes = {}
        for decoder in ("libdav1d", "libaom-av1"):
            reconstruction = decode(capture, decoder, ffmpeg)
            require(len(reconstruction) == 6 * width * expected["height"] * 3 // 2, "decoded picture count or geometry changed")
            hashes[decoder] = sha256(reconstruction).hexdigest()
        require(len(set(hashes.values())) == 1, "the independent AV1 reconstructions differ")
        recorded["stock_i420_sha256"] = hashes
    return {**report, "restoration_verified": True, "archive_sha256": digest(archive_path),
            "decoder_tool": decoder_tool, "exact_pictures": len(SEQUENCE) * 6}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("campaign", "plan", "image"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--ffmpeg", help="FFmpeg with dav1d and libaom support")
    args = parser.parse_args()
    print(json.dumps(collect(args.campaign, args.plan, args.image, args.ffmpeg), indent=2))
