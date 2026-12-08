#!/usr/bin/env python3
"""Validate the copied package and compile its BAR helper as an ordinary user."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess


def digest(path):
    digest = sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def prepare(root, seal):
    if os.geteuid() == 0:
        raise ValueError("prepare the BAR helper as the ordinary user")
    pins_path = root / "source-pins.json"
    if digest(pins_path) != seal:
        raise ValueError("source pins must match the staged package receipt")
    pins = json.loads(pins_path.read_text())
    for name, expected in pins["files"].items():
        relative = PurePosixPath(name)
        path = root / relative
        if (relative.is_absolute() or ".." in relative.parts or path.resolve() != path.absolute()
                or not re.fullmatch("[0-9a-f]{64}", expected) or digest(path) != expected):
            raise ValueError(f"package source pin changed: {name}")
    binary = root / "hawkeye-bar-replay"
    build_path = root / "host-build.json"
    if any(p.exists() or p.is_symlink() for p in (binary, build_path)):
        raise ValueError("prepare a fresh package copy")
    command = ["/usr/bin/cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
               "-o", str(binary), str(root / "hawkeye_bar_replay.c")]
    subprocess.run(command, check=True, env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"})
    host = {"source_pins_sha256": seal, "host_c_sha256": pins["files"]["hawkeye_bar_replay.c"],
            "bar_replay_sha256": digest(binary), "commands": [command]}
    with build_path.open("x") as file:
        json.dump(host, file, indent=2)
        file.write("\n")
    print("HOST_HELPER_SHA256", host["bar_replay_sha256"])


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source_pins_sha256")
    prepare(Path(__file__).resolve().parent, cli.parse_args().source_pins_sha256)
