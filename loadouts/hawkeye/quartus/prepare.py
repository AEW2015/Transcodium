#!/usr/bin/env python3
"""Prepare a verified HawkEye 1080p ProRes-to-PCM source project."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil


RECIPE = Path(__file__).resolve().with_name("prores-hevc-1080p")
AVC_PROFILE = "prores-avc-1080p"
ASSET = re.compile(r"@([a-zA-Z0-9_]+)@")


def checked_file(path, expected):
    path = path.resolve(strict=True)
    with path.open("rb") as source:
        actual = hashlib.file_digest(source, "sha256").hexdigest()
    if actual != expected:
        raise ValueError(f"SHA-256 differs for {path}. Expected {expected}, found {actual}")
    return path


def tcl_path(path):
    value = str(path)
    if "\n" in value or "\r" in value:
        raise ValueError(f"Quartus file paths must fit on one line: {path!r}")
    return '"' + re.sub(r'(["\\\[\]\$])', r"\\\1", value) + '"'


def prepare(assets, output, profile=RECIPE.name):
    manifest_path = RECIPE / "manifest.json"
    overlay = None
    if profile == AVC_PROFILE:
        profile_dir = RECIPE.with_name(profile)
        profile_manifest = json.loads((profile_dir / "manifest.json").read_text())
        if profile_manifest["base_profile"] != RECIPE.name:
            raise ValueError("AVC overlay refers to a different common recipe")
        checked_file(manifest_path, profile_manifest["base_manifest_sha256"])
        overlay = profile_manifest["source_files"]
    elif profile != RECIPE.name:
        raise ValueError(f"Unknown HawkEye profile {profile!r}")

    manifest = json.loads(manifest_path.read_text())
    checked = {
        name: checked_file(RECIPE / name, sha) for name, sha in manifest["source_files"].items()
    }
    if overlay is not None:
        if not overlay or overlay.keys() - checked.keys():
            raise ValueError("AVC overlay must replace files from the common recipe")
        for name, sha in overlay.items():
            checked[name] = checked_file(profile_dir / name, sha)
    external = {
        token: checked_file(assets / spec["filename"], spec["sha256"])
        for token, spec in manifest["external_assets"].items()
    }
    project = manifest["project"]
    template_name = f"{project}.qsf.in"
    template = checked.pop(template_name).read_text()
    if set(ASSET.findall(template)) != external.keys():
        raise ValueError("Quartus template and external asset inventory disagree")
    qsf = ASSET.sub(lambda match: tcl_path(external[match[1]]), template)
    output.mkdir(parents=True)
    for name, source in checked.items():
        destination = output / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
    (output / f"{project}.qsf").write_text(qsf)
    return output / f"{project}.qpf"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("assets", type=Path, help="directory containing the checked Quartus assets or symlinks")
    parser.add_argument("output", type=Path, help="new directory for the materialized project")
    parser.add_argument("--profile", choices=(RECIPE.name, AVC_PROFILE), default=RECIPE.name,
                        help="output codec recipe, defaults to prores-hevc-1080p")
    args = parser.parse_args()
    try:
        print(prepare(args.assets, args.output, args.profile))
    except (OSError, ValueError) as exception:
        parser.exit(1, f"{parser.prog}: {exception}\n")


if __name__ == "__main__":
    main()
