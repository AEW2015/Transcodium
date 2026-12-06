#!/usr/bin/env python3
"""Verify or reconstruct the Modular ES dual-codec V4 Quartus project."""

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile


HERE = Path(__file__).resolve().parent
MANIFEST = HERE / "source-manifest.json"
MANIFEST_SHA256 = "8ed3ef932b1a8d3f5746c5cebdb675b9878f6a8bb8006aedb31338bba87f7246"
IMAGE_SHA256 = "c8c779ccc76bb9b1ccb23c980cbf8529b9af46df1099f13ec2d9501b72d21f9f"


def verify_file(path, expected):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    if digest.hexdigest() != expected:
        raise ValueError(f"SHA-256 mismatch for {path}: expected {expected}, got {digest.hexdigest()}")


def is_external(name):
    return name.startswith(("bank2b/", "src/", "vendor/"))


def stage(archive, destination, manifest):
    if destination.exists() or destination.is_symlink():
        raise ValueError(f"choose a new destination: {destination}")
    with tempfile.TemporaryDirectory(dir=destination.parent) as scratch:
        project = Path(scratch) / "project"
        project.mkdir()
        for name, digest in manifest.items():
            source = (archive if is_external(name) else HERE / "v4") / name
            target = project / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            verify_file(target, digest)
        shutil.copyfile(MANIFEST, project / MANIFEST.name)
        # Reserve this destination exclusively. A concurrent stage keeps its own tree.
        destination.mkdir()
        try:
            project.replace(destination)
        except OSError:
            destination.rmdir()
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="list every input, its source and its qualified SHA-256")
    verify = commands.add_parser("verify", help="verify the published sources or a complete archive")
    verify.add_argument("archive", type=Path, nargs="?", help="optional full archived project")
    verify.add_argument("--image", action="store_true", help="also check the archived board-tested SOF")
    build = commands.add_parser("stage", help="assemble a verified project in a new directory")
    build.add_argument("archive", type=Path, help="board/IP inputs under bank2b/, src/ and vendor/")
    build.add_argument("destination", type=Path, help="new directory under an existing parent")
    args = parser.parse_args()
    verify_file(MANIFEST, MANIFEST_SHA256)
    manifest = json.loads(MANIFEST.read_bytes())
    if args.command == "list":
        for name, digest in manifest.items():
            print("archive" if is_external(name) else "repo", digest, name, sep="\t")
    elif args.command == "verify":
        if args.image and args.archive is None:
            verify.error("--image requires an archive directory")
        root = args.archive or HERE / "v4"
        inputs = manifest if args.archive else {n: h for n, h in manifest.items() if not is_external(n)}
        for name, digest in inputs.items():
            verify_file(root / name, digest)
        print(f"Verified {len(inputs)} project inputs in {root}.")
        if args.image:
            verify_file(args.archive / "output_files/codec_pio.sof", IMAGE_SHA256)
            print(f"Verified archived V4 image {IMAGE_SHA256}.")
    else:
        stage(args.archive, args.destination, manifest)
        print(f"Staged and verified {len(manifest)} project inputs in {args.destination}.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        sys.exit(str(error))
