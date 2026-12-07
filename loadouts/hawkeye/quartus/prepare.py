#!/usr/bin/env python3
"""Prepare a verified HawkEye 1080p transcoder source project."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil


RECIPE = Path(__file__).resolve().with_name("prores-hevc-1080p")
AVC_PROFILE = "prores-avc-1080p"
PROFILES = (RECIPE.name, AVC_PROFILE, "prores-av1-1080p", "hevc-av1-1080p")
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
    if profile not in PROFILES:
        raise ValueError(f"Unknown HawkEye profile {profile!r}")
    manifest_path = RECIPE / "manifest.json"
    common = json.loads(manifest_path.read_text())
    recipe = RECIPE.with_name(profile)
    manifest = json.loads((recipe / "manifest.json").read_text()) if recipe != RECIPE else common
    if recipe != RECIPE:
        checked_file(manifest_path, manifest["base_manifest_sha256"])
    if profile == AVC_PROFILE:
        overlay = manifest["source_files"]
        if manifest["base_profile"] != RECIPE.name or not overlay or overlay.keys() - common["source_files"].keys():
            raise ValueError("AVC overlay must replace files from the common recipe")
        checked = {name: checked_file(RECIPE / name, sha) for name, sha in common["source_files"].items()}
        checked.update({name: checked_file(recipe / name, sha) for name, sha in overlay.items()})
        manifest = common
    else:
        shared = manifest.get("shared_files", {})
        sources = manifest["source_files"]
        if shared.keys() - sources.keys() or any(common["source_files"].get(origin) != sources[name]
                                                for name, origin in shared.items()):
            raise ValueError("Shared Quartus sources differ from the common recipe")
        checked = {name: checked_file(RECIPE / shared[name] if name in shared else recipe / name, sha)
                   for name, sha in sources.items()}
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
    parser.add_argument("--profile", choices=PROFILES, default=RECIPE.name,
                        help="transcoder recipe, defaults to prores-hevc-1080p")
    args = parser.parse_args()
    try:
        print(prepare(args.assets, args.output, args.profile))
    except (OSError, ValueError) as exception:
        parser.exit(1, f"{parser.prog}: {exception}\n")


if __name__ == "__main__":
    main()
