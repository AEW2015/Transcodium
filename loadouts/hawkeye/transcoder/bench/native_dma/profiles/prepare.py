#!/usr/bin/env python3
"""Materialize one checked HawkEye native Linux diagnostic source profile."""

import argparse
from hashlib import sha256
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent


def checked_bytes(path, digest):
    contents = path.read_bytes()
    if sha256(contents).hexdigest() != digest:
        raise ValueError(f"SHA-256 differs for {path.name}")
    return contents


def prepare(profile, output, firmware=None):
    files = {name: checked_bytes(HERE / item["path"], item["sha256"])
             for name, item in profile["sources"].items()}
    if item := profile.get("provenance"):
        files["host-source.json"] = checked_bytes(HERE / item["path"], item["sha256"])
    if firmware:
        candidates = profile["firmware_sha256"]
        if firmware.name not in candidates:
            raise ValueError("firmware filename does not match the selected profile")
        files[firmware.name] = checked_bytes(firmware, candidates[firmware.name])
    output.mkdir(parents=True)
    for name, contents in files.items():
        (output / name).write_bytes(contents)


def main():
    profiles = json.loads((HERE / "profiles.json").read_text())
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=profiles)
    parser.add_argument("output", type=Path, help="new module source directory")
    parser.add_argument("--firmware", type=Path, help="optional known fixture image to verify and stage")
    args = parser.parse_args()
    try:
        prepare(profiles[args.profile], args.output, args.firmware)
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
