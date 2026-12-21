#!/usr/bin/env python3
"""Stage the four-vector forward transform pipeline on the exact narrow q116 profile."""

from argparse import ArgumentParser
import json
from pathlib import Path

from replay_wide_av1_transport import replace
from stage_p1_q116_coeff_timing import NARROW_IDCT, PARENT, coefficient_oracle_parent
from stage_p1_q116_idct import LINE, SQUARE
from stage_p1_wide_av1 import canonical, paired_sources, sha, write_profile
from stage_q116_idct_four_register import CONTROL_SHA


PROFILE = "interleaved-four-vector-forward-dct"
HERE = Path(__file__).resolve().parent


def sources(project):
    control = {name: (project / name).read_bytes() for name in CONTROL_SHA}
    if {name: sha(data) for name, data in control.items()} != CONTROL_SHA:
        raise ValueError("the exact narrow q116 transform cores differ")
    forward = (HERE / "av1_fdct_interleaved_line.sv").read_bytes()
    line = control[LINE] + b"\n// verilator lint_off DECLFILENAME\n" + forward + b"// verilator lint_on DECLFILENAME\n"
    square = control[SQUARE].decode()
    square = replace(square, """    // Read the following inverse vector while the current one enters its slot.
    assign prefetch_vector = INVERSE && phase == START_VECTOR && line[1:0] != 2'd3;""",
                     """    // Read the following vector while the current one enters its slot.
    assign prefetch_vector = phase == START_VECTOR && line[1:0] != 2'd3;""")
    square = replace(square, "        av1_dct_line #(.SIZE(SIZE)) butterfly (",
                     "        av1_fdct_interleaved_line #(.SIZE(SIZE)) butterfly (")
    square = replace(square, "                    if (INVERSE) line <= line & ~address_t'(3);",
                     "                    line <= line & ~address_t'(3);")
    square = replace(square, "                end else if (!INVERSE || line[1:0] == 2'd3) begin",
                     "                end else if (line[1:0] == 2'd3) begin")
    return {LINE: line, SQUARE: square.encode()}


def stage(control, output):
    parent, prep, verify = paired_sources(control)
    profile = json.loads((control / "profile.json").read_text())
    current = profile["source_identity"]
    if (parent != NARROW_IDCT or profile["base_id"] != parent or sha(canonical(current)) != parent or
            coefficient_oracle_parent(current) != PARENT):
        raise ValueError("expected the exact narrow q116 source profile and original coefficient oracle")
    changes = sources(control / "fit-project")
    if changes != sources(control / "model-project"):
        raise ValueError("forward transform overrides differ across the fit and model decks")
    linux = control / "linux-module"
    host = {name: (linux / name).read_bytes() for name in current["linux_source_sha256"]}
    spec = current["firmware"]
    firmware = (linux / spec["name"]).read_bytes()
    if ({name: sha(data) for name, data in host.items()} != current["linux_source_sha256"] or
            sha(firmware) != spec["sha256"] or len(firmware) != spec["bytes"]):
        raise ValueError("the exact narrow q116 Linux source or firmware differs")
    identity = {**current, "parent": parent, "forward_transform": PROFILE,
                "scope": "P1 q116 interleaved forward and inverse transforms with transport timing cuts",
                "rtl_changes_sha256": {**current["rtl_changes_sha256"], **{name: sha(data) for name, data in changes.items()}}}
    return write_profile(control, output, prep, verify, identity, changes, host, firmware)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("narrow_profile", type=lambda path: Path(path).resolve(strict=True))
    parser.add_argument("output", type=lambda path: Path(path).resolve())
    args = parser.parse_args()
    print(stage(args.narrow_profile, args.output)["base_id"])
