#!/usr/bin/env python3
"""Verify a PR manifest and stream its exact image bytes through the BAR loader."""

import argparse
import fcntl
import hashlib
import os
from pathlib import Path
import subprocess

from pr_manifest import verify


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host_binary", type=Path)
    parser.add_argument("resource0", type=Path)
    parser.add_argument("base_manifest", type=Path)
    parser.add_argument("persona_manifest", type=Path)
    args = parser.parse_args()
    try:
        persona = verify(args.base_manifest, args.persona_manifest)
        partial = persona["partial_image"]
        path = args.persona_manifest.resolve().parent / partial["path"]
        image = path.read_bytes()
        if hashlib.sha256(image).hexdigest() != partial["sha256"]:
            raise ValueError("the bytes read for loading differ from the verified partial image")
        fd = os.memfd_create("hawkeye-pr-image", os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
        with os.fdopen(fd, "w+b") as stream:
            stream.write(image)
            stream.flush()
            fcntl.fcntl(stream, fcntl.F_ADD_SEALS, fcntl.F_SEAL_SEAL | fcntl.F_SEAL_SHRINK |
                        fcntl.F_SEAL_GROW | fcntl.F_SEAL_WRITE)
            stream.seek(0)
            return subprocess.run([str(args.host_binary.resolve(strict=True)), str(args.resource0), "load-verified",
                                   persona["base_build_id"], str(persona["interface_version"]),
                                   str(persona["persona_id"])], stdin=stream).returncode
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(status=1, message=f"{parser.prog}: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
