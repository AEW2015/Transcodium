#!/usr/bin/env python3
"""Test one original Blackmagic packet through the opt-in q116 board model."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
from runpy import run_path
import sys

from replay_wide_av1_transport import HAWKEYE
from replay_p1_wide_av1 import fixture_timestamps, paced_bench
from stage_p1_wide_av1 import HERE, P1, canonical, paired_sources, replace, sha
from test_prores_luma_column_raster import digest


DECK_RESULT = HERE / "p1-q116-eight-tap-deck-result.json"
ORACLE = HERE / "p1-q116-eight-tap-first-frame-oracle.json"
LOCAL_DECK_RESULT = HERE / "p1-q116-local-fences-eight-tap-cancel.json"
LOCAL_ORACLE = HERE / "p1-q116-local-fences-eight-tap-first-frame-oracle.json"
FRAME_BYTES, FRAME_LINES = 3110400, 97200
DEADLINE_NS = 50_000_000


def pinned_inputs(args):
    base, _, _ = paired_sources(args.deck)
    profile_path = args.deck / "profile.json"
    profile = json.loads(profile_path.read_text())
    identity = profile["source_identity"]
    boundary = json.loads(DECK_RESULT.read_text())
    oracle_receipt = ORACLE
    if base != boundary["candidate_base_id"]:
        boundary = json.loads(LOCAL_DECK_RESULT.read_text())
        oracle_receipt = LOCAL_ORACLE
    if (sha(canonical(identity)) != base or not identity.get("eight_tap_model_only") or
            base != boundary["candidate_base_id"] or digest(profile_path) != boundary["candidate_profile_sha256"]):
        raise ValueError("expected the exact linted, error-tested q116 eight-tap paired model")
    if digest(args.oracle / "result.json") != digest(oracle_receipt):
        raise ValueError("expected the matched one-frame Q8 oracle receipt")
    oracle = json.loads(oracle_receipt.read_text())
    if (oracle["eight_tap_deck_id"] != base or oracle["codec_profile"] != identity["codec_profile"] or
            oracle["encoder_parent_id"] != identity["parent"] or
            oracle["source_pts_dts_duration"] != [0, 0, 1001] or oracle["source_time_base"] != "1/30000"):
        raise ValueError("the filtered camera oracle differs from the staged profile or first original picture")
    output_frame, = oracle["encoded_frames"]
    filtered, obu = args.oracle / "private-oracle-input.nv12", args.oracle / "camera.av1.obu"
    for path, pin, size in ((args.packet, oracle["original_prores_sha256"], oracle["original_prores_bytes"]),
                            (filtered, oracle["filtered_nv12_sha256"], FRAME_BYTES),
                            (obu, output_frame["sha256"], output_frame["bytes"])):
        if digest(path) != pin or path.stat().st_size != size:
            raise ValueError(f"fixture digest or extent changed for {path.name}")
    return profile, oracle, output_frame, filtered, obu


def bench_sources(args, identity, oracle, output_frame, native, upload):
    project = args.deck / "model-project"
    _, testbench = native["native_proof"](project)
    testbench = upload["wide_bench"](testbench)
    input_bytes = oracle["original_prores_bytes"]
    testbench = paced_bench(testbench, [{"bytes": input_bytes}])
    capacity, caps = identity["packet_capacity_bytes"], identity["c2h_caps"]
    testbench = replace(testbench, "OUTPUT_STRIDE = 65536;", f"OUTPUT_STRIDE = {capacity};")
    testbench = replace(testbench, "row.output_capacity = 65536;", f"row.output_capacity = {capacity};")
    signature = "        if (value != 32'h48444332) $fatal(1, \"C2H signature missing\");"
    testbench = replace(testbench, signature, signature + f"\n        bar_read(32'h488, value);\n"
                        f"        if (value != 32'h{caps:08x}) $fatal(1, \"wide C2H capability missing\");")
    bench = args.output / "board_tb.sv"
    bench.write_text(testbench)
    header = args.output / "fixed_hevc_fixture.svh"
    header.write_text(f"localparam int input_bytes [1] = '{{{input_bytes}}};\n"
                      f"localparam int output_bytes [1] = '{{{output_frame['bytes']}}};\n" +
                      fixture_timestamps([oracle["source_pts_dts_duration"]]))
    common = native["BOARD"]["COMMON"] / "rtl"
    memory = args.output / "memory.sv"
    memory.write_text(replace((common / "memory.sv").read_text(), "sequence_id < 24", "sequence_id < 1"))
    return [*native["model_sources"](project), common / "ip_model.sv", memory, common / "arria10_pr_avmm_bfm.sv",
            bench, HAWKEYE / "tests/prores-lt-functional/p1_surface_fence_probe.sv", HERE / "p1_eight_tap_surface_probe.sv"]


def timestamp(trace, marker, detail=""):
    times = re.findall(rf"^{marker} {detail}ns=(\d+)$", trace, re.M)
    if len(times) != 1:
        raise ValueError(f"expected one observed {marker} event")
    return int(times[0])


def score(trace, decoder_oracle, output, board, ffmpeg, output_frame):
    release = timestamp(trace, "PRORES_DUPLEX_RELEASE_START")
    uploaded = timestamp(trace, "PRORES_DUPLEX_UPLOADED", f"sequence=0 bytes={decoder_oracle['original_prores_bytes']} ")
    accepted = timestamp(trace, "PRORES_DUPLEX_DESCRIPTOR_ACCEPTED", "sequence=0 ")
    decode_start = timestamp(trace, "PRORES_PHASE decode_started", "slot=0 ")
    surface_bytes = timestamp(trace, "PRORES_EIGHT_TAP_SURFACE_EXACT", f"bytes={FRAME_BYTES} lines={FRAME_LINES} ")
    surface = timestamp(trace, "PRORES_STRIPE_SURFACE", "sequence=0 ")
    first_read = timestamp(trace, "PRORES_PHASE surface_read_started", "slot=0 ")
    pixels_retired = timestamp(trace, "PRORES_PHASE pixels_retired", "slot=0 ")
    codec_done = timestamp(trace, "PRORES_PHASE codec_done", "slot=0 ")
    fenced_output = timestamp(trace, "PRORES_DUPLEX_FENCED", f"sequence=0 bytes={output_frame['bytes']} ")
    captured = timestamp(trace, "PRORES_DUPLEX_NATIVE_EXACT", f"sequence=0 bytes={output_frame['bytes']} ")
    fences = [tuple(map(int, values)) for values in re.findall(r"^PRORES_STRIPE_FENCED sequence=0 stripe=(\d+) lines=(\d+) ns=(\d+)$",
                                                               trace, re.M)]
    if ([stripe for stripe, _, _ in fences] != list(range(17)) or [lines for _, lines, _ in fences] != [5760] * 16 + [5040] or
            fences != sorted(fences, key=lambda row: row[2]) or surface != surface_bytes or
            not (release < uploaded <= decode_start <= accepted < fences[0][2] <= first_read <= fences[-1][2] < surface <=
                 pixels_retired < codec_done <= fenced_output < captured) or
            "HAWKEYE_PRORES_NATIVE_DUPLEX_EXACT frames=1 " not in trace):
        raise ValueError("the board model did not retire one correctly fenced filtered frame in order")
    capture = output / "capture.obu"
    if digest(capture) != output_frame["sha256"] or capture.stat().st_size != output_frame["bytes"]:
        raise ValueError("native C2H differs from the independent AV1 oracle")
    board["check_decoders"](capture, "obu", decoder_oracle["stock_decoded_i420_sha256"], ffmpeg, None)
    return {"surface_bytes_verified_against_independent_oracle": FRAME_BYTES, "surface_lines_verified": FRAME_LINES,
            "stripe_fence_ns_from_release": [stamp - release for _, _, stamp in fences],
            "release_to_h2c_completion_ns": uploaded - release, "release_to_descriptor_accepted_ns": accepted - release,
            "decode_start_to_complete_surface_ns": surface - decode_start, "first_surface_read_ns_from_release": first_read - release,
            "decode_start_to_codec_completion_ns": codec_done - decode_start,
            "codec_completion_to_host_ns": captured - codec_done, "release_to_host_ns": captured - release,
            "release_to_host_budget_ns": DEADLINE_NS, "within_release_deadline": captured - release <= DEADLINE_NS}


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("deck", "packet", "oracle", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    profile, oracle, output_frame, filtered, obu = pinned_inputs(args)
    args.output.mkdir(mode=0o700)
    fixture = args.output / "fixture"
    fixture.mkdir()
    (fixture / "frame-0.prores").symlink_to(args.packet)
    (fixture / "frame-0.obu").symlink_to(obu)
    sys.path.insert(0, str(P1))
    try:
        native = run_path(str(P1 / "replay_p1_stripe.py"))
        upload = run_path(str(HAWKEYE / "tests/prores-lt-functional/compare_p1_upload_width.py"))
    finally:
        sys.path.pop(0)
    sources = bench_sources(args, profile["source_identity"], oracle, output_frame, native, upload)
    helper = native["BOARD"]["HELPER"]
    tool = helper["resolve_tool"](args.verilator)
    environment = helper["verilator_environment"](tool)
    obj, model = args.output / "obj", args.deck / "model-project"
    command = [tool, "--binary", "-j", "1", "--Mdir", obj, "--output-split", "10000", "-CFLAGS", "-O2",
               "--timing", "--assert", "-Wno-fatal", "--top-module", "hawkeye_pio_replay_tb", f"-I{args.output}", *sources]
    helper["run_logged"](command, model, args.output / "build.log", environment)
    log = args.output / "replay.log"
    helper["run_logged"]([obj / "Vhawkeye_pio_replay_tb", f"+fixture={fixture}", f"+capture={args.output / 'capture.obu'}",
                          f"+scaler-nv12={filtered}", "+pace-ns=31250000", "+timeout-ns=80000000"], model, log)
    coverage = score(log.read_text(), oracle, args.output, native["BOARD"], args.ffmpeg, output_frame)
    receipt = {"scope": "One original Blackmagic frame through modeled native H2C, eight-tap, q116 AV1 and C2H",
               "physical": False, "codec_clock_hz": 125_000_000, "platform": "P1 board-top RTL with PCIe and DDR BFMs",
               "candidate_base_id": profile["base_id"], "candidate_profile_sha256": digest(args.deck / "profile.json"),
               "board_bench_sha256": digest(args.output / "board_tb.sv"), "fixture_header_sha256": digest(args.output / "fixed_hevc_fixture.svh"),
               "surface_check_sha256": digest(HERE / "p1_eight_tap_surface_probe.sv"), "memory_bfm_sha256": digest(args.output / "memory.sv"),
               "original_packet_sha256": oracle["original_prores_sha256"], "source_pts_dts_duration": oracle["source_pts_dts_duration"],
               "source_time_base": oracle["source_time_base"], "independent_surface_sha256": oracle["filtered_nv12_sha256"],
               "capture": output_frame, "stock_decoder_i420_sha256": oracle["stock_decoded_i420_sha256"],
               "replay_log_sha256": digest(log), **coverage}
    (args.output / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(args.output / "result.json", flush=True)
    if not coverage["within_release_deadline"]:
        raise ValueError("modeled first-frame release to host exceeds the 50 ms budget")


if __name__ == "__main__":
    main()
