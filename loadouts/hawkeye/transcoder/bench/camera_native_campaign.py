#!/usr/bin/env python3
"""Prepare a fixed Blackmagic farm campaign for an exact timing-qualified image."""

from argparse import ArgumentParser
from datetime import datetime, timezone
from hashlib import file_digest, sha256
import importlib
import json
import os
from pathlib import Path
import re
from shutil import copyfile
from struct import Struct
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import camera_native_farm as packager
from farm_bar0_smoke import frame_paths


MIB = 1024 * 1024
PROFILES = {
    (1, 6, 3): "hawkeye-blackmagic-lt-p1",
    (1, 60, 600): "hawkeye-blackmagic-lt-p1-600s",
    (4, 12, 3): "hawkeye-blackmagic-lt-p4",
    (4, 60, 600): "hawkeye-blackmagic-lt-p4-600s",
    (1, packager.FULL_CLIP_PICTURES, packager.FULL_CLIP_COMMAND_SECONDS): "hawkeye-blackmagic-lt-p1-full",
    (4, packager.FULL_CLIP_PICTURES, packager.FULL_CLIP_COMMAND_SECONDS): "hawkeye-blackmagic-lt-p4-full",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def read(path):
    return json.loads(path.read_text())


def write(path, data):
    with path.open("x") as stream:
        stream.write(json.dumps(data, indent=2) + "\n")


def checked_host(sources):
    host = read(sources / "host-source.json")
    persona = host["persona_id"]
    group = host["group"]
    seconds = host["duration_seconds"]
    variant = host.get("profile_variant")
    wide_av1 = packager.WIDE_AV1_VARIANTS.get(variant)
    full_clip = (group, seconds) == (packager.FULL_CLIP_PICTURES, packager.FULL_CLIP_COMMAND_SECONDS)
    expected_releases = group if full_clip else 32 * seconds
    require((persona, group, seconds) in PROFILES and host["release_fps"] == 32 and
            host["release_count"] == expected_releases and len(host["frames"]) == group and
            re.fullmatch(r"[a-f0-9]{64}", host["base_id"]), "invalid fixed camera profile")
    if variant is not None:
        expected = {
            packager.WIDE_AV1_Q118_SUSTAINED: (1, 60, 600),
            packager.WIDE_AV1_Q116_FULL: (1, packager.FULL_CLIP_PICTURES, packager.FULL_CLIP_COMMAND_SECONDS),
        }.get(variant, (1, 6, 3))
        require(wide_av1 is not None and (persona, group, seconds) == expected and
                host.get("minimum_configured_read_request_bytes") == 256 and
                host.get("keyframe_policy") == "all-intra" and
                host.get("c2h_capabilities") == wide_av1[0], "invalid fixed camera profile")
    require((persona, group, seconds) != (1, 60, 600) or variant == packager.WIDE_AV1_Q118_SUSTAINED,
            "the sustained AV1 campaign requires the wide q118 module")
    firmware_name = wide_av1[1] if wide_av1 else f"blackmagic-prores-lt-p{persona}-{group}.hwp"
    require(host["firmware"] == f"hawkeye/{firmware_name}", "unexpected native firmware name")
    files = host["sources"]
    require({"Makefile", "hawkeye_native_diag.c", "native-fixture.json", firmware_name}.issubset(files),
            "the host-source inventory is incomplete")
    for name, expected in files.items():
        path = sources / name
        require(Path(name).name == name and not path.is_symlink() and digest(path) == expected,
                f"staged host file differs from its source seal: {name}")
    native = read(sources / "native-fixture.json")
    require(host["manifest_sha256"] == files["native-fixture.json"] and
            all(native[field] == host[field] for field in native), "the native fixture identity changed")
    input_sizes = [row["input_bytes"] for row in host["frames"]]
    output_sizes = [row["output_bytes"] for row in host["frames"]]
    if full_clip or variant == packager.WIDE_AV1_Q118_SUSTAINED:
        require(host["distinct_source_pictures"] == len({row["input_sha256"] for row in host["frames"]}) == group,
                "this camera campaign requires a distinct input access unit for every picture")
    if full_clip:
        require(host["source_time_base"] == "1/30000" and
                all((row["original_index"], row["source_pts"], row["source_dts"], row["duration"]) ==
                    (index, 1001 * index, 1001 * index, 1001) for index, row in enumerate(host["frames"])),
                "the full-clip campaign must preserve every original Blackmagic timestamp in order")
    firmware = sources / firmware_name
    layout = Struct(f"<8s{group * 2}I")
    with firmware.open("rb") as stream:
        magic, *sizes = layout.unpack(stream.read(layout.size))
        require(magic == b"HWPFX001" and sizes == input_sizes + output_sizes and
                sum(sizes) + layout.size == firmware.stat().st_size, "native firmware layout or frame extents changed")
        for index, row in enumerate(host["frames"]):
            require(row["fixture_index"] == index, "native fixture ordinals differ")
            for kind in ("input", "output"):
                size = row[f"{kind}_bytes"]
                require(size > 0 and file_digest_limited(stream, size) == row[f"{kind}_sha256"],
                        f"sealed firmware {kind} bytes differ at picture {index}")
        require(not stream.read(1), "trailing bytes in native firmware")
    if persona == 4 or variant in (packager.WIDE_AV1_Q118_SUSTAINED, packager.WIDE_AV1_Q116_FULL):
        capture_bytes = 84 + host["release_count"] * 92 + sum(output_sizes)
        require(host["compact_capture_limit"] == capture_bytes and
                host["minimum_configured_read_request_bytes"] == 256, "compact capture or PCIe read boundary differs")
    else:
        capture_bytes = 32 + host["release_count"] * 40 + host["release_count"] // group * sum(output_sizes)
    return host, firmware, max(capture_bytes, firmware.stat().st_size)


def file_digest_limited(stream, size):
    checksum = sha256()
    while size:
        data = stream.read(min(MIB, size))
        require(data, "short native firmware frame")
        checksum.update(data)
        size -= len(data)
    return checksum.hexdigest()


def checked_module(sources, host, module, receipt_path):
    record = read(receipt_path)
    inputs = {name: seal for name, seal in host["sources"].items()
              if name == "Makefile" or Path(name).suffix in (".c", ".h")}
    require(record["kernel_release"] == packager.KERNEL and record["base_id"] == host["base_id"] and
            record["host_source_sha256"] == digest(sources / "host-source.json") and
            record["compiled_sources"] == inputs and record["module_sha256"] == digest(module),
            "farm module receipt differs from the checked host sources or module")
    notes = subprocess.check_output(["/usr/bin/readelf", "-n", module], text=True)
    modinfo = subprocess.check_output(["/usr/bin/readelf", "-p", ".modinfo", module], text=True)
    require(re.findall(r"^\s*Build ID: ([a-f0-9]+)\s*$", notes, re.M) == [record["module_build_id"]] and
            re.findall(r"\]\s*vermagic=(\S+)", modinfo) == [packager.KERNEL], "farm module build identity or kernel differs")
    return record


def lab_runner(lab):
    bench = lab / "transcoder/bench"
    require(all((bench / name).is_file() for name in ("hawkeye_codec_campaign.tcl", "restore_native_sram.tcl")),
            "expected the reviewed HawkEye SRAM campaign and restore Tcl in the mounted lab deck")
    os.environ["HAWKEYE_LAB_WORKTREE"] = str(lab)
    os.environ["HAWKEYE_LAB_TCL"] = str(bench)
    return importlib.import_module("run_sram_campaign")


def profile_for(sources, host, firmware, limit, build):
    key = (host["persona_id"], host["group"], host["duration_seconds"])
    suffix = PROFILES[key]
    wide_av1 = packager.WIDE_AV1_VARIANTS.get(host.get("profile_variant"))
    if wide_av1:
        suffix += wide_av1[2]
    return packager.Profile(suffix=suffix, source_dir=str(sources), fixture=firmware.name, persona=key[0],
                            group=key[1], seconds=(key[2],), allowed_base=host["base_id"],
                            compact=key[0] == 4 or host.get("profile_variant") in
                            (packager.WIDE_AV1_Q118_SUSTAINED, packager.WIDE_AV1_Q116_FULL),
                            artifact_limit_mib=max(64, (limit + MIB - 1) // MIB),
                            module_sha=build["module_sha256"], build_id=build["module_build_id"],
                            release_count=host["release_count"] if key[1] == packager.FULL_CLIP_PICTURES else None)


def stage_replay(fixture, staging, host):
    manifest_file = fixture / "manifest.json"
    manifest = read(manifest_file)
    persona = host["persona_id"]
    require(host["fixture_manifest_sha256"] == digest(manifest_file) and persona == manifest["persona_id"],
            "original compressed fixture identity differs")
    replay = staging / "replay"
    staging.mkdir(mode=0o700)
    replay.mkdir(mode=0o700)
    rows = []
    all_keyframes = persona == 4 or host.get("profile_variant") in packager.WIDE_AV1_VARIANTS
    for row in host["frames"]:
        index, original = row["fixture_index"], row["original_index"]
        expected = manifest["frames"][original]
        require(all(type(expected[key]) is int and expected[key] == int(all_keyframes or key == "random_access" or
                                                                      original % 3 == 0)
                    for key in ("random_access", "keyframe")), "camera flags differ from the frozen profile")
        for source, target, kind in zip(frame_paths(fixture, persona, original), frame_paths(replay, persona, index),
                                        ("input", "output"), strict=True):
            require(source.stat().st_size == row[f"{kind}_bytes"] and digest(source) == row[f"{kind}_sha256"],
                    f"original camera {kind} bytes differ at picture {index}")
            copyfile(source, target)
        rows.append(expected)
    write(replay / "manifest.json", {**manifest, "frames": rows, "first_group_sha256": host["capture_sha256"],
                                      "native_fixture_sha256": host["manifest_sha256"]})


def reviewed_timing(image, global_path, named_path, host):
    global_audit, named = read(global_path), read(named_path)
    image_sha = digest(image)
    require(global_audit["base_id"] == named["base_id"] == host["base_id"] and
            global_audit["sof_sha256"] == named["sof_sha256"] == image_sha and
            global_audit["routed_timing_pass"] is named["routed_timing_pass"] is named["named_timing_pass"] is True and
            named["routed_summary_sha256"] == digest(global_path), "image must pass the exact global and named timing audits")
    return {**global_audit, "named_timing_pass": True, "named_audit_sha256": digest(named_path),
            "global_audit_sha256": digest(global_path)}


def stage_admin(args, host, firmware, limit):
    deadline = datetime.strptime(args.expiry, "%Y%m%d%H%M%SZ").replace(tzinfo=timezone.utc)
    require(datetime.now(timezone.utc) < deadline, "the reviewed timed grant has already expired")
    timing = reviewed_timing(args.image, args.global_audit, args.named_audit, host)
    build = checked_module(args.host, host, args.module, args.module_receipt)
    timing.update(host_source_sha256=build["host_source_sha256"], module_build_receipt_sha256=digest(args.module_receipt),
                  firmware_sha256=digest(firmware), native_fixture_sha256=host["manifest_sha256"],
                  duration_seconds=host["duration_seconds"], group=host["group"], release_count=host["release_count"])
    profile = profile_for(args.host, host, firmware, limit, build)
    final = args.staging / "admin"
    require(not final.exists() and not final.is_symlink(), "the administrator staging bundle already exists")
    with TemporaryDirectory(prefix="hawkeye-camera-admin-", dir=args.staging) as temporary:
        temporary = Path(temporary)
        timing_path = temporary / "timing-receipt.json"
        write(timing_path, timing)
        staged = temporary / "admin"
        packager.package(profile, args.image, timing_path, args.module, staged, args.expiry)
        require(digest(args.host / "host-source.json") == build["host_source_sha256"],
                "the reviewed host source changed during packaging")
        staged.rename(final)
    print(json.dumps({"installer_sha256": digest(final / "install_farm_native.py"), "grant_until_utc": args.expiry,
                      "staged_assets": str(final), "fixed_seconds": host["duration_seconds"],
                      "base_id": host["base_id"], "module_build_receipt_sha256": digest(args.module_receipt)}))


def run_campaign(args, host, firmware, limit, runner):
    admin = args.staging / "admin"
    build, timing = read(admin / "build.json"), read(admin / "timing-receipt.json")
    require(build["kernel_release"] == packager.KERNEL and build["base_id"] == timing["base_id"] == host["base_id"] and
            build["firmware_sha256"] == timing["firmware_sha256"] == digest(firmware) and
            build["sof_sha256"] == timing["sof_sha256"] == digest(args.image) and
            build["minimum_configured_read_request_bytes"] == host["minimum_configured_read_request_bytes"] and
            build["routed_timing_receipt_sha256"] == digest(admin / "timing-receipt.json") and
            timing["host_source_sha256"] == digest(args.host / "host-source.json") and
            timing["native_fixture_sha256"] == host["manifest_sha256"] and
            all(timing[field] == host[field] for field in ("duration_seconds", "group", "release_count")) and
            timing["routed_timing_pass"] is timing["named_timing_pass"] is True, "staged farm campaign identity differs")
    profile = profile_for(args.host, host, firmware, limit, build)
    if profile.release_count is not None:
        require(build.get("release_count") == profile.release_count, "the permit has a different release count")
    tooling = SimpleNamespace(PROFILES={profile.suffix: profile}, timing_pass=packager.timing_pass)
    runner.run(args.image, args.staging / "replay", args.output, profile.group, "fixed-native", profile.persona,
               seconds=host["duration_seconds"], timing_receipt=admin / "timing-receipt.json", fixed_profile=profile.suffix,
               fixed_native_tools=tooling)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("host", type=lambda value: Path(value).resolve(), help="sealed native camera host directory")
    actions = parser.add_subparsers(dest="action", required=True)
    prepare = actions.add_parser("prepare")
    stage = actions.add_parser("stage-admin")
    campaign = actions.add_parser("run")
    for command, fields in ((prepare, ("fixture", "staging")),
                            (stage, ("image", "global_audit", "named_audit", "module", "module_receipt", "staging")),
                            (campaign, ("image", "staging", "output"))):
        for field in fields:
            command.add_argument(field, type=lambda value: Path(value).resolve())
    campaign.add_argument("--lab", required=True, type=lambda value: Path(value).resolve())
    stage.add_argument("--expiry", required=True)
    args = parser.parse_args()
    host, firmware, limit = checked_host(args.host)
    if args.action == "prepare":
        stage_replay(args.fixture, args.staging, host)
        return
    if args.action == "stage-admin":
        stage_admin(args, host, firmware, limit)
    else:
        run_campaign(args, host, firmware, limit, lab_runner(args.lab))


if __name__ == "__main__":
    main()
