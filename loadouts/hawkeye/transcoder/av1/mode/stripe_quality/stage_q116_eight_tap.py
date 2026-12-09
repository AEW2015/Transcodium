#!/usr/bin/env python3
"""Opt in to the experimental eight-tap camera front end on an exact paired q116 deck."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path
import sys

from replay_wide_av1_transport import HAWKEYE
from stage_p1_wide_av1 import DECKS, HERE, P1, canonical, paired_sources, replace, sha, write_profile
from stage_q116_local_fences import WRITER_PROOF as ROW_SLOTS_PROOF, local_fence_oracle_matches
from test_prores_luma_column_raster import NATIVE_SOURCES, digest, simulation
from test_prores_q8_bank2b import WRITER


PARENT = "da58770ea3e278ddd294f7efd7635063b2a9bd7ec0ce7424427d3d611b880500"
REPLACE = "codec-rtl/prores_frame_half_nv12.sv"
JOIN = "codec-rtl/prores_frame_decode.sv"
FRONT_END = "prores_frame_half_nv12_eight_tap.sv"
DEPENDENCIES = ("prores_luma_column_raster.sv", "scale_luma_q8_lanes.sv", "scale_luma_q8_raster.sv", "q8_luma_raster_columns.sv")
NATIVE_PROOF = HERE / "prores-luma-column-raster-result.json"
FILTER_PROOF = HERE / "prores-q8-luma-frame-result.json"
WRITER_PROOF = HERE / "prores-q8-bank2b-result.json"
LOCAL_FENCES_MODEL = HERE / "p1-q116-local-fences-model-result.json"


def sources(project, expected_writer=WRITER):
    exact = json.loads(NATIVE_PROOF.read_text())["original_decoder_port"]["source_sha256"]
    deck = project / "codec-rtl"
    if {name: sha((deck / name).read_bytes()) for name in exact} != exact:
        raise ValueError("the native decoder, normalization, or existing box scaler changed")
    if {name: sha((deck / name).read_bytes()) for name in expected_writer} != expected_writer:
        raise ValueError("the exact paired Bank 2B writer or fence changed")
    filter_proof = json.loads(FILTER_PROOF.read_text())
    writer_proof = json.loads(WRITER_PROOF.read_text())
    evidence = {**filter_proof["rtl_sha256"], **writer_proof["adapter_stage_sha256"]}
    parts = {name: (HERE / name).read_bytes() for name in (FRONT_END, *DEPENDENCIES)}
    if any(sha(parts[name]) != evidence[name] for name in DEPENDENCIES):
        raise ValueError("a transpose or filter differs from its exact standalone proof")
    # Workers latch failure before they can finish retiring their offered column.
    # An experimental consumer may already have backpressured that column. Let
    # the running join flag the error and drain the held pixel independently.
    join = replace((project / JOIN).read_text(), "                if (worker_done[lane] && worker_status[lane] != 0) failed_status = worker_status[lane];",
                   "                if (state == RUN && worker_status[lane] != 0) failed_status = worker_status[lane];")
    # The existing manifested compile unit carries the new module definitions on both decks.
    return {REPLACE: b"\n".join(parts.values()), JOIN: join.encode()}, {name: sha(data) for name, data in parts.items()}


def stage(control, output):
    parent, preparation, verify = paired_sources(control)
    prior = json.loads((control / "profile.json").read_text())
    original = prior["source_identity"]
    if (prior["base_id"] != parent or sha(canonical(original)) != parent or
            {deck: sha((control / deck / "preparation.json").read_bytes()) for deck in DECKS} != prior["preparation_sha256"]):
        raise ValueError("the eight-tap experiment requires a verified paired q116 deck")
    references = [NATIVE_PROOF, FILTER_PROOF, WRITER_PROOF]
    expected_writer = WRITER
    if parent != PARENT:
        local_fences = json.loads(LOCAL_FENCES_MODEL.read_bytes())
        if (not local_fence_oracle_matches(original) or parent != local_fences["base_id"] or
                prior["preparation_sha256"] != local_fences["preparation_sha256"]):
            raise ValueError("the eight-tap experiment requires the original q116 or sealed local-fence control")
        row_slots = json.loads(ROW_SLOTS_PROOF.read_bytes())["candidate_sources_sha256"]
        writer_changes = {name.removeprefix("codec-rtl/"): pin for name, pin in row_slots.items()}
        if not writer_changes or not writer_changes.keys() <= WRITER.keys():
            raise ValueError("the row-slot proof must modify only the known Bank 2B writer sources")
        expected_writer = {**WRITER, **writer_changes}
        references.extend((ROW_SLOTS_PROOF, LOCAL_FENCES_MODEL))
    changes, parts = sources(control / "model-project", expected_writer)
    if sources(control / "fit-project", expected_writer) != (changes, parts):
        raise ValueError("the native front end differs across the paired control decks")
    linux = control / "linux-module"
    host = {name: (linux / name).read_bytes() for name in original["linux_source_sha256"]}
    spec = original["firmware"]
    firmware = (linux / spec["name"]).read_bytes()
    if {name: sha(data) for name, data in host.items()} != original["linux_source_sha256"] or sha(firmware) != spec["sha256"]:
        raise ValueError("the paired control firmware or host ABI sources changed")
    identity = {**original, "parent": parent, "scope": "Opt-in q116 native eight-tap luma board-top experiment",
                "eight_tap_model_only": True, "av1_oracle_requires_filtered_surface": True,
                "inherited_firmware_for_model_abi_provenance_only": True,
                "eight_tap_source_sha256": parts,
                "eight_tap_reference_receipts_sha256": {path.name: sha(path.read_bytes()) for path in references},
                "rtl_changes_sha256": {**original["rtl_changes_sha256"], **{name: sha(data) for name, data in changes.items()}}}
    return write_profile(control, output, preparation, verify, identity, changes, host, firmware)


def lint(candidate, executable):
    base, _, _ = paired_sources(candidate)
    manifest = json.loads((candidate / "profile.json").read_text())
    if not manifest["source_identity"].get("eight_tap_model_only") or manifest["base_id"] != base:
        raise ValueError("expected the separately staged eight-tap model deck")
    sys.path.insert(0, str(P1))
    try:
        native = run_path(str(P1 / "replay_p1_stripe.py"))
    finally:
        sys.path.pop(0)
    helpers = native["BOARD"]["HELPER"]
    tool = helpers["resolve_tool"](executable)
    project = candidate / "model-project"
    common = native["BOARD"]["COMMON"] / "rtl"
    bench = candidate / "board-lint.sv"
    bench.write_text(replace(native["BOARD"]["P1_BENCH"].read_text(), "COUNT = 24,", "COUNT = 1,"))
    # Shape-only constants for elaboration. The real oracle gets its own fixture.
    (candidate / "fixed_hevc_fixture.svh").write_text("localparam int input_bytes [24] = '{default: 1722088};\n"
                                                      "localparam int output_bytes [24] = '{default: 1024};\n")
    command = [tool, "--lint-only", "--timing", "--assert", "--top-module", "hawkeye_pio_replay_tb", "-Wno-fatal", f"-I{candidate}",
               *native["model_sources"](project), common / "ip_model.sv", common / "memory.sv", common / "arria10_pr_avmm_bfm.sv", bench]
    helpers["run_logged"](command, project, candidate / "model-lint.log", helpers["verilator_environment"](tool))
    print(candidate / "model-lint.log")


def cancel_test(candidate, fixture, executable):
    reference = json.loads(FILTER_PROOF.read_text())
    packet, raw = fixture / "private-first.icpf", fixture / "private-reference.yuv"
    if digest(packet) != reference["first_packet_sha256"] or digest(raw) != reference["fixed_point_reference_sha256"]:
        raise ValueError("cancellation needs the exact original ProRes packet and complete matched host surface")
    base, _, _ = paired_sources(candidate)
    helpers = run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))
    tool = helpers["resolve_tool"](executable)
    environment = helpers["verilator_environment"](tool)
    deck = candidate / "model-project/codec-rtl"
    native = [deck / f"{name}.sv" for name in NATIVE_SOURCES] + [deck / name for name in WRITER]
    top = "q116_eight_tap_cancel_replay"
    bench = (HERE / f"{top}.sv", HERE / f"{top}_tb.cpp")
    warnings = ("-Wno-WIDTHEXPAND", "-Wno-UNSIGNED")
    cases = simulation(candidate / "cancel-replay", tool, environment, top, (*native, *bench), "Q116_EIGHT_TAP_CANCEL_EXACT",
                       packet, raw, cases=4, warnings=warnings)
    if [case["mode"] for case in cases] != [1, 0, 2, 0] or any(bool(case["status"]) != bool(case["mode"]) for case in cases):
        raise ValueError("the exact deck did not exercise both failures and clean recovery")
    receipt = {"scope": "Q116 eight-tap staged production decoder and Bank 2B error drain", "physical": False,
               "candidate_base_id": base, "candidate_profile_sha256": digest(candidate / "profile.json"),
               "packet_sha256": digest(packet), "fixed_point_reference_sha256": digest(raw),
               "tested_rtl_sha256": {str(path.relative_to(deck)): digest(path) for path in native},
               "testbench_sha256": {path.name: digest(path) for path in bench}, "coverage": cases}
    (candidate / "cancel-result.json").write_text(json.dumps(receipt, indent=2) + "\n")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("parent", type=lambda value: Path(value).resolve())
    parser.add_argument("output", type=lambda value: Path(value).resolve())
    parser.add_argument("--lint", action="store_true")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--cancel-test", type=lambda value: Path(value).resolve(),
                        help="private fixture directory created by test_prores_q8_luma_frame.py")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("output must be a new experiment directory")
    print(stage(args.parent, args.output)["base_id"], flush=True)
    if args.lint:
        lint(args.output, args.verilator)
    if args.cancel_test:
        cancel_test(args.output, args.cancel_test, args.verilator)
