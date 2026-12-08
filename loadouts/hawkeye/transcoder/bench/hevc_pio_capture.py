"""Collect the fixed HEVC-to-AV1 BAR0 pacing diagnostic."""

import argparse
from dataclasses import dataclass
from hashlib import file_digest, sha256
import json
from pathlib import Path
import shutil
import subprocess
import tarfile

from farm_bar0_smoke import frame_paths
from verify_paced_trace import NS_PER_SECOND, score


HELPER = "/root/hawkeye-hevc-pio32/paced_bar0.py"
MANIFEST_SHA256 = "1414878a0c88f211363d11a1a0c234c511a9653189f6a264aaec3a7c31d15881"
BASE_ID = "b25ae38f3f09823f068829487da7fe12506995ebb9ce115cfab0866ac9cff15f"
RATE = 32


@dataclass(frozen=True)
class Profile:
    persona: int
    geometry: tuple[int, int]
    helper: str
    manifest: str
    base: str
    fps: int
    playout_ns: int
    queue: int


HD = Profile(2, (1920, 1080), HELPER, MANIFEST_SHA256, BASE_ID, RATE, 50_000_000, 1)
UHD = Profile(11, (3840, 2160), "/root/hawkeye-hevc-uhd-pio15/paced_bar0.py",
              "79c1fb809e00107c3ab160765c20bfe6a5645864c54fac2dc8b5b55ae7682cb9",
              "1f331234a207684b3a6eb0d2c0b5bc03246de0daef3c03a51f33a2b656ffdc14", 15, 80_000_000, 2)
PROFILES = {3: HD, 600: HD, 8: UHD}


def digest(path):
    with path.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def command(seconds):
    return ["/usr/bin/python3", "-IB", PROFILES[seconds].helper, "--seconds", str(seconds)]


def validate_baseline(path, image, image_sha256, bundle, seconds):
    profile = PROFILES[seconds]
    receipt = json.loads(path.read_text())
    required = {"persona_id": profile.persona, "output_size": list(profile.geometry),
                "manifest_sha256": profile.manifest,
                "pictures_exact": 24, "restoration_verified": True}
    if profile == UHD:
        control = "89ff0d6273fa48ffa9fb1934b3610b9027493f2ec2f28a2af4f22c81158c7a9b"
        preparation = image.parent.parent / "preparation.json"
        prepared_sha = "7db5c7500c9e0e936672c391325a55e5c814d5fc2067298c5c87a0d2398838ee"
        assembled_sha = "bf39c0205dc2e78f1e68ea2c18f2e6b41f0d3f03754c255a2efcd42eb7f41986"
        if digest(path) != control or digest(preparation) != prepared_sha or image_sha256 != assembled_sha:
            raise ValueError("the UHD pacing run requires the pinned P4 replay and assembled P8 project")
        receipt = next(run for run in receipt["runs"] if run["persona_id"] == profile.persona)
    else:
        required.update(image_sha256=image_sha256, base_build_id=profile.base)
    if any(receipt.get(key) != value for key, value in required.items()):
        raise ValueError("the HEVC pacing candidate needs its restored 24-picture reference replay")
    if digest(bundle / "manifest.json") != profile.manifest:
        raise ValueError("The local HEVC fixture differs from the fixed pacing bundle")


def collect(output, bundle, seconds, image_sha256, baseline_sha256, archive_path=None):
    profile = PROFILES[seconds]
    manifest_path = bundle / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    group = b"".join(frame_paths(bundle, profile.persona, index)[1].read_bytes() for index in range(24))
    if sha256(group).hexdigest() != manifest["capture_sha256"]:
        raise ValueError("The local HEVC golden capture changed")
    count = profile.fps * seconds
    expected = sha256(group * (count // 24)).hexdigest()
    capture = output / "capture.obu"
    trace = output / "trace.jsonl"
    with tarfile.open(archive_path or output / "farm-pio.tar", mode="r:") as archive:
        members = archive.getmembers()
        if [member.name for member in members] != [trace.name, capture.name] or any(
                not member.isfile() for member in members):
            raise ValueError("The farm HEVC pacing archive does not have the expected two files")
        if members[0].size > count * 1536 + 4096 or members[1].size != len(group) * (count // 24):
            raise ValueError("The farm HEVC pacing archive has unexpected file sizes")
        for member, destination in zip(members, (trace, capture)):
            with archive.extractfile(member) as source, destination.open("xb") as target:
                shutil.copyfileobj(source, target)
    if digest(capture) != expected:
        raise ValueError("The captured HEVC pacing output differs from the repeated oracle")
    with trace.open() as source:
        rows = [json.loads(line) for line in source]
    if len(rows) != count + 1:
        raise ValueError("The HEVC pacing trace has an unexpected picture count")
    header = rows[0]
    if (header.get("expected_programmed_base_id"), header.get("fixture_manifest_sha256"),
            header.get("duration_seconds"), header.get("capture_sha256"), header.get("transport")) != (
                profile.base, profile.manifest, seconds, expected, "pcie-pio"):
        raise ValueError("The HEVC pacing trace header differs from the approved profile")
    report = score(rows, manifest, profile.fps, seconds, profile.playout_ns, profile.queue)
    if profile == UHD:
        start = header["start_ns"]
        report["deadline_misses_at_15_hz_interval"] = sum(
            row["host_complete_ns"] > start + (row["sequence"] + 1) * NS_PER_SECOND // profile.fps
            for row in rows[1:]
        )
    report.update(image_sha256=image_sha256, base_build_id=profile.base, baseline_receipt_sha256=baseline_sha256,
                  trace_sha256=digest(trace), capture_sha256=expected, fixture_manifest_sha256=profile.manifest)
    (output / "pio-paced-score.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


def run(ssh, output, bundle, seconds, image_sha256, baseline_sha256):
    with (output / "farm-pio.log").open("xb") as log, (output / "farm-pio.tar").open("xb") as capture:
        result = subprocess.run([*ssh, "sudo", "-n", *command(seconds)], stdout=capture,
                                stderr=log, timeout=seconds + 130)
    logs = (output / "farm-pio.log").read_text()
    if result.returncode or sum(line.startswith("HAWKEYE_PACED_BAR0_PASS ") for line in logs.splitlines()) != 1:
        return "farm_fail"
    try:
        report = collect(output, bundle, seconds, image_sha256, baseline_sha256)
    except (OSError, ValueError, RuntimeError, KeyError, tarfile.TarError) as error:
        print(f"HEVC pacing capture failed verification: {error}", flush=True)
        return "farm_fail"
    print(json.dumps(report), flush=True)
    return "farm_pass"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="binary capture archive from the paced producer")
    parser.add_argument("bundle", type=Path, help="the exact fixed fixture directory")
    parser.add_argument("image", type=Path, help="the fitted SOF used for the capture")
    parser.add_argument("baseline", type=Path, help="the matching restored baseline replay receipt")
    parser.add_argument("output", type=Path, help="new directory for the unpacked and scored capture")
    parser.add_argument("--seconds", required=True, type=int, choices=sorted(PROFILES))
    args = parser.parse_args()
    try:
        image_sha = digest(args.image)
        validate_baseline(args.baseline, args.image, image_sha, args.bundle, args.seconds)
        args.output.mkdir(parents=True)
        report = collect(args.output, args.bundle, args.seconds, image_sha, digest(args.baseline), args.archive)
    except (OSError, ValueError, KeyError, RuntimeError, tarfile.TarError) as error:
        parser.error(str(error))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
