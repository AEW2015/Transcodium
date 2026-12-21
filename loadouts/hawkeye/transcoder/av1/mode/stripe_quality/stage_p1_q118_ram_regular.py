#!/usr/bin/env python3
"""Stage the source-verified q118 RAM decks with the faster regular interval writer."""

from argparse import ArgumentParser
import json
from pathlib import Path

from profile_stripe_tiles import merge_regular_interval_normalize
from stage_p1_wide_av1 import HERE, canonical, paired_sources, sha, write_profile


PARENT = "cb064258e0e320ce2f7f392881608811dc2966348c21040116970ad8b5dc3396"
WRITER = "codec-rtl/av1_tile_range_writer.sv"
CONTROL_WRITER = "726c9d9a103422d7c1a0d6222b5c7eece336e51b060b17d6bdfa806c38a63874"
UPDATED_WRITER = "41354a6acdf1446298f26306e38bb6d2e9f18a64dfcb68006667d550d7cc0595"
SIX_PICTURE_EVIDENCE = "aea4a8c8c80e102c9dc1665ece13d6943e562cc9a82a37e9a34b938f05b37e44"


def stage(control, output):
    parent, prepar, verify = paired_sources(control)
    profile = json.loads((control / "profile.json").read_text())
    source_identity = profile["source_identity"]
    if parent != PARENT or profile["base_id"] != parent or sha(canonical(source_identity)) != parent:
        raise ValueError("expected the source-bound q118 transpose RAM parent")
    for deck, expected in profile["preparation_sha256"].items():
        if sha((control / deck / "preparation.json").read_bytes()) != expected:
            raise ValueError(f"q118 RAM {deck} preparation differs")

    evidence = json.loads((HERE / "q118-regular-interval-result.json").read_text())["six_picture_continuity"]
    if sha(canonical(evidence)) != SIX_PICTURE_EVIDENCE:
        raise ValueError("expected the checked six-picture normalization evidence")
    writer = (control / "fit-project" / WRITER).read_bytes()
    if sha(writer) != CONTROL_WRITER:
        raise ValueError("the q118 RAM writer differs from the measured control")
    updated = merge_regular_interval_normalize(writer.decode()).encode()
    if sha(updated) != UPDATED_WRITER:
        raise ValueError("the staged range writer differs from the measured normalization candidate")

    host_root = control / "linux-module"
    host = {name: (host_root / name).read_bytes() for name in source_identity["linux_source_sha256"]}
    if {name: sha(data) for name, data in host.items()} != source_identity["linux_source_sha256"]:
        raise ValueError("q118 RAM Linux source differs from the paired image")
    firmware_spec = source_identity["firmware"]
    firmware = (host_root / firmware_spec["name"]).read_bytes()
    if len(firmware) != firmware_spec["bytes"] or sha(firmware) != firmware_spec["sha256"]:
        raise ValueError("q118 RAM camera firmware differs from the paired image")

    identity = {**source_identity, "parent": parent, "scope": "P1 q118 transpose RAM and faster regular interval writer",
                "codec_profile": {**source_identity["codec_profile"], "range_writer_sha256": UPDATED_WRITER},
                "normalization_evidence_sha256": SIX_PICTURE_EVIDENCE,
                "rtl_changes_sha256": {**source_identity["rtl_changes_sha256"], WRITER: UPDATED_WRITER}}
    return write_profile(control, output, prepar, verify, identity, {WRITER: updated}, host, firmware)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("q118_ram_profile", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("the output directory must be new")
    print(stage(args.q118_ram_profile.resolve(), args.output.resolve())["base_id"])


if __name__ == "__main__":
    main()
