#!/usr/bin/env python3
"""Prepare the tested HawkEye 1080p ProRes-to-HEVC source project."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil


RECIPE = Path(__file__).resolve().with_name("prores-hevc-1080p")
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


def prepare(assets, output):
    manifest = json.loads((RECIPE / "manifest.json").read_text())
    checked = {
        name: checked_file(RECIPE / name, sha) for name, sha in manifest["source_files"].items()
    }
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
    args = parser.parse_args()
    try:
        print(prepare(args.assets, args.output))
    except (OSError, ValueError) as exception:
        parser.exit(1, f"{parser.prog}: {exception}\n")


if __name__ == "__main__":
    main()
