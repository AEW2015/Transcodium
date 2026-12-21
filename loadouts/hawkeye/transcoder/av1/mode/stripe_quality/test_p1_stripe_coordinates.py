#!/usr/bin/env python3
"""Compare direct resident stripe requests against the original P1 source."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
from runpy import run_path

from p1_q118_sixty import BASE
from replay_wide_av1_transport import HAWKEYE, replace
from stage_p1_stripe_coordinates import SOURCE, changed_sources
from stage_p1_wide_av1 import canonical, sha


BENCH = Path(__file__).resolve().with_name("av1_p1_stripe_coordinate_tb.sv")


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("control", "candidate", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    control = args.control / "model-project"
    candidate = args.candidate / "model-project"
    profile = json.loads((args.candidate / "profile.json").read_text())
    identity = profile["source_identity"]
    if identity["parent"] != BASE or sha(canonical(identity)) != profile["base_id"]:
        raise ValueError("expected the source-bound coordinate profile")
    expected = changed_sources(control)
    for name, data in expected.items():
        if ((candidate / name).read_bytes() != data or (args.candidate / "fit-project" / name).read_bytes() != data
                or identity["rtl_changes_sha256"][name] != sha(data)):
            raise ValueError(f"staged coordinate source differs at {name}")
    work = args.output
    work.mkdir()
    reference = work / "av1_camera_nv12_source_control.sv"
    reference.write_text(replace((control / SOURCE).read_text(), "module av1_camera_nv12_source #(",
                                 "module av1_camera_nv12_source_control #("))

    helper = run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))
    tool = helper["resolve_tool"](args.verilator)
    obj = work / "obj"
    command = [tool, "--binary", "-j", "1", "--Mdir", obj, "--timing", "--assert", "-Wno-fatal",
               "--top-module", "av1_p1_stripe_coordinate_tb", reference, candidate / SOURCE, BENCH]
    helper["run_logged"](command, work, work / "build.log", helper["verilator_environment"](tool))
    log = work / "run.log"
    helper["run_logged"]([obj / "Vav1_p1_stripe_coordinate_tb"], work, log)
    rows = [tuple(map(int, row)) for row in re.findall(
        r"^coordinate_tile=(\d+) requests=(\d+) held_cycles=(\d+) luma=(\d+) cb=(\d+) cr=(\d+)$",
        log.read_text(), re.M)]
    rows.sort()
    if ([row[0] for row in rows] != [0, 1] or
            any(count != 261120 or held == 0 or (luma, cb, cr) != (261120, 65280, 65280)
                for _, count, held, luma, cb, cr in rows)):
        raise ValueError("incomplete source-coordinate comparison")
    report = {"scope": "Full-raster source request and sample equivalence with per-tile backpressure",
              "physical_hardware": False, "routed_timing": False,
              "control_base_id": BASE, "candidate_base_id": profile["base_id"],
              "preparation_sha256": profile["preparation_sha256"],
              "updated_sources_sha256": {name: sha(data) for name, data in expected.items()},
              "testbench_sha256": sha(BENCH.read_bytes()), "resident_stripe_classifications_per_request": 17,
              "bottom_padding_address_equivalent": True, "identical_handshake_and_returned_samples": True,
              "valid_tile_word_requests": sum(row[1] for row in rows),
              "tiles": [dict(zip(("tile", "requests", "held_cycles", "luma", "cb", "cr"), row, strict=True))
                        for row in rows]}
    print(json.dumps(report, indent=2))
    (work / "result.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
