#!/usr/bin/env python3
"""Stage or run the fixed HEVC-to-AV1 campaign for the joined BAR-read image."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from stage_joined import HERE, PARENT, replay

sys.path.insert(0, str(HERE.parents[1] / "transcoder/bench"))
from camera_native_campaign import checked_module, lab_runner
import camera_native_farm as packager


def read(path):
    return json.loads(path.read_text())


def checked_host(path):
    host = read(path / "host-source.json")
    models = (read(HERE / name) for name in ("joined-model-result.json", "h2c-bar-followup-result.json"))
    model = next((report for report in models if report["base_id"] == host["base_id"]), None)
    inventory = HERE.parents[1] / "transcoder/bench/native_dma/profiles"
    profile = read(inventory / "profiles.json")["p2-module"]
    pin = profile["provenance"]
    snapshot = read(replay.checked(inventory / pin["path"], pin["sha256"]))
    if (model is None or any(host[key] != model[key] for key in ("fit_preparation_sha256", "model_result_sha256"))
            or host["sources"] != snapshot["sources"] or host["fixture_manifest_sha256"] != snapshot["manifest_sha256"]
            or host["firmware"] != Path(snapshot["firmware"]).name
            or host["firmware_sha256"] != snapshot["sources"][host["firmware"]]):
        raise ValueError("the host stage differs from the exact joined P2 fit, model, or firmware")
    for name, digest in snapshot["sources"].items():
        replay.checked(path / name, digest)
    return host


def reviewed_timing(fit, named, hip, host):
    audit = run_path(str(HERE.parent / "prores-lt-functional/audit_timing.py"))
    corners = audit["CORNERS"]
    prep = read(replay.checked(fit / "preparation.json", host["fit_preparation_sha256"]))
    if host["minimum_configured_read_request_bytes"] != prep.get("minimum_configured_read_request_bytes", 128):
        raise ValueError("the host and fit PCIe read boundaries differ")
    report = audit["collect_global"](fit, host["base_id"])
    if not report["routed_timing_pass"]:
        raise ValueError("the exact P2 image fails global routed timing")
    paths = named / "paths.tsv"
    rows = audit["rows"](paths)
    groups = ("address-admission", "readback", "request-metadata")
    if host["base_id"] == read(HERE / "h2c-bar-followup-result.json")["base_id"]:
        groups += ("bar-predecode-admission", "bar-predecode-readback")
    checks = {(group, corner, test) for group in groups for corner in corners for test in ("setup", "hold")}
    if (len(rows) != len(checks) or {(row["group"], row["corner"], row["check"]) for row in rows} != checks
            or not all(float(row["slack_ns"]) >= 0 and int(row["launch_count"]) > 0 and int(row["capture_count"]) > 0
                       for row in rows)):
        raise ValueError("the routed P2 BAR audit is incomplete or misses timing")
    counts = audit["rows"](hip / "corners.tsv")
    if (len(counts) != 4 or {row["corner"] for row in counts} != corners
            or any(row["failing_paths"] != "0" for row in counts) or audit["rows"](hip / "failing.tsv")):
        raise ValueError("the direct HIP setup audit is incomplete or misses timing")
    return {**report, "named_timing_pass": True, "read_stage_report_sha256": replay.digest(paths),
            "hip_report_sha256": replay.digest(hip / "corners.tsv")}


def campaign_profile(source, host, build, seconds):
    return packager.Profile(suffix=f"hawkeye-hevc-native-duplex-{seconds}s", source_dir=str(source),
                            fixture=host["firmware"], seconds=(seconds,), persona=2, group=replay.COUNT,
                            compact=False, allowed_base=host["base_id"], module_sha=build["module_sha256"],
                            build_id=build["module_build_id"], artifact_limit_mib=64)


def stage_admin(args, host):
    build = checked_module(args.host, host, args.module, args.module_receipt)
    timing = reviewed_timing(args.fit, args.named, args.hip, host)
    profile = campaign_profile(args.host, host, build, args.seconds)
    image = args.fit / "output_files" / (replay.PROJECT + ".sof")
    timing.update(duration_seconds=args.seconds, host_source_sha256=build["host_source_sha256"],
                  module_build_receipt_sha256=replay.digest(args.module_receipt), firmware_sha256=host["firmware_sha256"])
    with TemporaryDirectory(prefix="hawkeye-p2-timing-") as temp:
        receipt = Path(temp) / "timing.json"
        receipt.write_text(json.dumps(timing, indent=2) + "\n")
        packager.package(profile, image, receipt, args.module, args.staging, args.expiry)
    print(args.staging / "install_farm_native.py")


def run(args, host):
    replay.fixture_data(args.fixture, PARENT)
    permit = read(args.staging / "build.json")
    receipt = args.staging / "timing-receipt.json"
    timing = read(receipt)
    if (permit["sof_sha256"] != replay.digest(args.image) or permit["firmware_sha256"] != host["firmware_sha256"]
            or permit["base_id"] != host["base_id"] or permit["routed_timing_receipt_sha256"] != replay.digest(receipt)
            or timing["duration_seconds"] != args.seconds
            or timing["host_source_sha256"] != replay.digest(args.host / "host-source.json")):
        raise ValueError("the staged P2 campaign does not match the exact image, driver, or duration")
    profile = campaign_profile(args.host, host, permit, args.seconds)
    tools = SimpleNamespace(PROFILES={profile.suffix: profile}, timing_pass=packager.timing_pass)
    lab_runner(args.lab).run(args.image, args.fixture, args.output, replay.COUNT, "fixed-native", 2,
                            seconds=args.seconds, timing_receipt=receipt, fixed_profile=profile.suffix,
                            fixed_native_tools=tools)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("host", type=Path)
    actions = parser.add_subparsers(dest="action", required=True)
    stage = actions.add_parser("stage-admin")
    board = actions.add_parser("run")
    for command, paths in ((stage, ("fit", "named", "hip", "module", "module_receipt", "staging")),
                           (board, ("image", "fixture", "staging", "output", "lab"))):
        for path in paths:
            command.add_argument(path, type=lambda value: Path(value).resolve())
        command.add_argument("--seconds", choices=(3, 600), type=int, required=True)
    stage.add_argument("--expiry", required=True)
    args = parser.parse_args()
    args.host = args.host.resolve()
    host = checked_host(args.host)
    if args.action == "stage-admin":
        stage_admin(args, host)
    else:
        run(args, host)


if __name__ == "__main__":
    main()
