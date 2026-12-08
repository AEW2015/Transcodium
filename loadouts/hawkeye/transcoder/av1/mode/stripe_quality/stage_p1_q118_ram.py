#!/usr/bin/env python3
"""Stage the prepared q118 P1 decks with block-RAM transpose banks."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path

from stage_p1_wide_av1 import HERE, canonical, paired_sources, sha, write_profile


PARENT = "c4fbc7114e89dd0f219b6da44d65285edd0a07c0cfa641ea846394a4186b3de2"
TRANSPOSE = "codec-rtl/p1-stripe/av1_dct_square_core.sv"


def stage(control, output):
    parent, prepar, verify = paired_sources(control)
    profile = json.loads((control / "profile.json").read_text())
    source_identity = profile["source_identity"]
    if parent != PARENT or profile["base_id"] != parent or sha(canonical(source_identity)) != parent:
        raise ValueError("expected the source-bound progressive q118 parent")
    for deck, expected in profile["preparation_sha256"].items():
        if sha((control / deck / "preparation.json").read_bytes()) != expected:
            raise ValueError(f"q118 {deck} preparation differs")
    host_root = control / "linux-module"
    host = {name: (host_root / name).read_bytes() for name in source_identity["linux_source_sha256"]}
    if {name: sha(data) for name, data in host.items()} != source_identity["linux_source_sha256"]:
        raise ValueError("q118 Linux source differs from the paired image")
    firmware_spec = source_identity["firmware"]
    firmware = (host_root / firmware_spec["name"]).read_bytes()
    if len(firmware) != firmware_spec["bytes"] or sha(firmware) != firmware_spec["sha256"]:
        raise ValueError("q118 private camera firmware differs from the paired image")
    make_ram = run_path(str(HERE.parents[1] / "quality/stage_av1_dct_ram.py"))["candidate"]
    updated = make_ram((control / "fit-project" / TRANSPOSE).read_bytes())
    identity = {**source_identity, "parent": parent, "scope": "P1 q118 with single-port transpose writes",
                "rtl_changes_sha256": {**source_identity["rtl_changes_sha256"], TRANSPOSE: sha(updated)}}
    return write_profile(control, output, prepar, verify, identity, {TRANSPOSE: updated}, host, firmware)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("q118_profile", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("the output directory must be new")
    print(stage(args.q118_profile.resolve(), args.output.resolve())["base_id"])
