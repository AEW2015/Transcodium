#!/usr/bin/env python3
"""Collect verified serial-stage timings from a restored HawkEye BAR0 campaign."""

import argparse
import json
from pathlib import Path
import re
from statistics import mean

from farm_bar0_smoke import CODEC_FILES, digest, require


STAGES = ("upload_and_stage_ns", "submit_to_fenced_status_ns", "fetch_and_release_ns")


def project_revision(project):
    revision_file = project / "hawkeye_prores_av1_fit.qpf"
    return re.search(r'PROJECT_REVISION\s*=\s*"([^"]+)"', revision_file.read_text())[1]


def collect(campaign, project, bundle, playlist=None):
    manifest = json.loads((bundle / "manifest.json").read_text())
    preparation = project / "preparation.json"
    if preparation.is_file():
        prepared = json.loads(preparation.read_text())
    else:
        # Timing-only scratch fits record all direct source hashes instead
        # of reusing a preparation receipt describing their parent RTL.
        preparation = project / "direct-source-sha256.json"
        revision = project_revision(project)
        top = (project / f"{revision}.sv").read_text()
        base_id = re.search(r"BASE_ID\s*=\s*256'h([0-9a-f]{64})", top)[1]
        boot_persona = re.search(r"BOOT_PERSONA_ID\(32'd(\d+)\)", top)
        prepared = {"revisions": [revision], "expected_base_id": base_id,
                    "boot_persona_id": int(boot_persona[1]) if boot_persona else 1}
        if not preparation.is_file():
            preparation = project / "candidate.json"
            require(json.loads(preparation.read_text())["release_base_id"] == base_id,
                    "scratch fit base ID differs from the candidate receipt")
    persona = manifest.get("persona_id", 1)
    require(prepared.get("boot_persona_id", 1) == persona, "image and fixture personas differ")
    shared = playlist or campaign
    transcript_path = shared / "campaign.log"
    transcript = transcript_path.read_text()
    route_log = transcript
    if playlist:
        name = re.escape(campaign.name)
        match = re.search(rf"^HAWKEYE_PLAYLIST_BEGIN {name}$.*?^HAWKEYE_PLAYLIST_EXACT {name}$",
                          transcript, re.M | re.S)
        require(match is not None, "playlist did not record a successful replay for this route")
        route_log = match[0]
    physical = (campaign / "farm-smoke.log").read_text()
    require("HAWKEYE_CODEC_BAR0_EXACT" in route_log and "HAWKEYE_BAR0_SMOKE_PASS" in physical,
            "physical BAR0 exact replay did not finish")
    require("RESTORE_NATIVE_SRAM_LINK_PASS" in transcript and
            (shared / "farm-before.log").read_bytes() == (shared / "farm-after.log").read_bytes(),
            "SRAM or farm restore did not verify")
    require(re.search(rf"^generation=1 persona={persona}\s", physical, re.M),
            "the loaded board reported the wrong persona or generation")

    revision = prepared["revisions"][0] if "revisions" in prepared else project_revision(project)
    reports = project / "output_files"
    image = reports / f"{revision}.sof"
    image_hash = digest(image)
    require(image_hash in route_log, "SOF does not match the image reported by the campaign")
    fitter = (reports / f"{revision}.fit.summary").read_text()
    timing = (reports / f"{revision}.sta.summary").read_text()
    slack = re.findall(r"^Type\s+: (Setup|Hold) '([^']+)'\nSlack\s+: (-?\d+\.\d+)", timing, re.M)
    worst = {}
    for kind in ("Setup", "Hold"):
        value, clock = min((float(value), clock) for entry, clock, value in slack if entry == kind)
        worst[kind.lower()] = {"slack_ns": value, "clock": clock}

    inputs = manifest["frames"]
    exact = [json.loads(row) for row in re.findall(r"^FRAME_EXACT (.*)$", physical, re.M)]
    rows = [dict((name, int(value)) for name, value in re.findall(r"(\w+)=(\d+)", row))
            for row in re.findall(r"^stream=.*$", physical, re.M)]
    require(len(inputs) == len(exact) == len(rows), "replay missed one or more fixture pictures")
    frames = []
    for index, (source, confirmed, sample) in enumerate(zip(inputs, exact, rows, strict=True)):
        require(index == confirmed["sequence"] == sample["sequence"] and sample["stream"] == 0 and
                sample["generation"] == 1 and confirmed["sha256"] == source["output_sha256"] and
                confirmed["bytes"] == sample["bytes"] == source["output_bytes"], f"frame mismatch at {index}")
        frames.append({"sequence": index, **source, "keyframe": bool(sample["keyframe"]),
                       **{stage: sample[stage] for stage in STAGES}})
    summary = {stage: {"minimum": min(row[stage] for row in frames),
                       "mean": round(mean(row[stage] for row in frames)),
                       "maximum": max(row[stage] for row in frames)} for stage in STAGES}
    summary["serial_stages_rate_fps"] = round(1e9 / sum(summary[stage]["mean"] for stage in STAGES), 4)
    summary["codec_service_reciprocal_fps"] = round(1e9 / summary[STAGES[1]]["mean"], 4)
    summary["h2c_payload_mb_per_second"] = round(sum(row["input_bytes"] for row in frames) /
                                                 sum(row[STAGES[0]] for row in frames) * 1e3, 4)
    summary["c2h_payload_mb_per_second"] = round(sum(row["output_bytes"] for row in frames) /
                                                 sum(row[STAGES[2]] for row in frames) * 1e3, 4)
    references = {name: manifest[name] for name in ("rtl_oracle_receipt_sha256", "source_manifest_sha256")
                  if name in manifest}
    require(references, "fixture manifest is missing its verified oracle provenance")
    return {
        "scope": "Single-stream unpaced BAR0 PIO hardware diagnostic",
        "persona_id": persona,
        "codec": dict(zip(("input", "output"), CODEC_FILES[persona], strict=True)),
        "output_size": manifest.get("output_size", [1920, 1080]),
        **({"distinct_source_pictures": manifest["distinct_source_pictures"]}
           if "distinct_source_pictures" in manifest else {}),
        "device": re.search(r"^Device\s+: (.*)$", fitter, re.M)[1],
        "quartus": re.search(r"^Quartus Prime Version\s+: (.*)$", fitter, re.M)[1],
        "base_build_id": prepared["expected_base_id"],
        "image_sha256": image_hash,
        "project_receipt_sha256": digest(preparation),
        "manifest_sha256": digest(bundle / "manifest.json"),
        "farm_smoke_log_sha256": digest(campaign / "farm-smoke.log"),
        "jtag_campaign_log_sha256": digest(transcript_path),
        **references,
        "pictures_exact": len(frames),
        "capture_bytes": sum(row["output_bytes"] for row in frames),
        "matched_oracle_capture_sha256": manifest["capture_sha256"],
        "matched_oracle_i420_sha256": manifest.get("i420_sha256"),
        "worst_slack": worst,
        "restoration_verified": True,
        "summary": summary,
        "frames": frames,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("campaign", type=Path)
    parser.add_argument("project", type=Path)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--playlist", type=Path, help="parent directory containing a shared campaign transcript")
    args = parser.parse_args()
    print(json.dumps(collect(args.campaign, args.project, args.bundle, args.playlist), indent=2))


if __name__ == "__main__":
    main()
