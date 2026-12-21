#!/usr/bin/env python3
"""Sweep native result reads using the C8 C2H engine and its asynchronous bridge."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
from runpy import run_path
from statistics import median
import subprocess

from stage_c2h_ar import HERE, PROJECT, checked_deck, digest, replace, write_decks
from stage_response_cut import C2H


C8 = "4b9d313da3d267bc7d478f5eecd112ec8b3a011ef1e5b8a0f9206945ef74898e"
CDC = "prepared/native_dma/hawkeye_c2h_burst_read_cdc.sv"
FIFO = "codec-rtl/native_stream_async_fifo.sv"
MEM = "rtl/support/hawkeye_mem_pkg.sv"
BENCH = HERE / "c2h_burst_width_tb.sv"
WIDTHS = (4, 8, 16)
LATENCIES = (8, 24)
PCM_SHA = "b63d9e6585a79cdc86e040422f11e02566099745234b2fa0874a0f1b1ab19f8d"


def adapt_sources(engine, bridge, width):
    """Keep admission and retirement logic unchanged, with one burst in flight."""
    if width not in WIDTHS:
        raise ValueError("expected 4, 8 or 16 result-read beats")
    if width == 8:
        return engine, bridge
    index_bits = width.bit_length() - 1
    count_bits = index_bits + 1
    count_range = f"[{index_bits}:0]"
    index_range = f"[{index_bits - 1}:0]"
    size = 32 * width
    control = engine.decode()
    for old, new in (
        ("payload_buffer[8]", f"payload_buffer[{width}]"),
        ("[2:0] fill_index, send_index", f"{index_range} fill_index, send_index"),
        ("[7:0] fill_slot", f"[{width - 1}:0] fill_slot"),
        ("[3:0] gathered_beats", f"{count_range} gathered_beats"),
        ("wire [3:0] offered_beats = !READ_BURST ? 4'd1 : left >= 256 ? 4'd8 :\n"
         "                               4'(left[7:5]) + 4'(|left[4:0]);",
         f"wire {count_range} offered_beats = !READ_BURST ? {count_bits}'d1 : left >= {size} ? "
         f"{count_bits}'d{width} :\n                               {count_bits}'(left[{index_bits + 4}:5])"
         f" + {count_bits}'(|left[4:0]);"),
        ("[7:0] partial_at_slot", f"[{width - 1}:0] partial_at_slot"),
        ("left < (READ_BURST ? 32'd256 : 32'd32)", f"left < (READ_BURST ? 32'd{size} : 32'd32)"),
        ("mem_request.arlen = {4'd0, offered_beats - 4'd1};",
         f"mem_request.arlen = {{{8 - count_bits}'d0, offered_beats - {count_bits}'d1}};"),
        ("{1'b0, fill_index} + 4'd1", f"{{1'b0, fill_index}} + {count_bits}'d1"),
        ("{1'b0, send_index} + 4'd1", f"{{1'b0, send_index}} + {count_bits}'d1"),
        ("slot < 8;", f"slot < {width};"),
        ("8'b1 << (offered_beats - 4'd1)", f"{width}'b1 << (offered_beats - {count_bits}'d1)"),
    ):
        control = replace(control, old, new)
    if control.count("fill_slot <= 8'b00000001;") != 2:
        raise ValueError("C8 fill-slot initialization changed")
    control = control.replace("fill_slot <= 8'b00000001;", f"fill_slot <= {width}'d1;")

    crossing = bridge.decode()
    for old, new in (
        ("at most eight 32-byte beats", f"at most {width} 32-byte beats"),
        ("[3:0] core_remaining, mem_remaining", f"{count_range} core_remaining, mem_remaining"),
        ("[3:0] response_credits", f"{count_range} response_credits"),
        ("wire [3:0] request_beats = {1'b0, held_length[2:0]} + 4'd1;",
         f"wire {count_range} request_beats = {{1'b0, held_length{index_range}}} + {count_bits}'d1;"),
        ("core_request.arlen[7:3] == 0", f"core_request.arlen[7:{index_bits}] == 0"),
        (".DEPTH(8)) responses", f".DEPTH({width})) responses"),
        ("{1'b0, core_request.arlen[2:0]} + 4'd1",
         f"{{1'b0, core_request.arlen{index_range}}} + {count_bits}'d1"),
        ("core_remaining - 4'd1", f"core_remaining - {count_bits}'d1"),
        ("mem_remaining - 4'd1", f"mem_remaining - {count_bits}'d1"),
    ):
        crossing = replace(crossing, old, new)
    return control.encode(), crossing.encode()


def measure(checked, control, fixture, output, tool, environment, width):
    output.mkdir()
    engine, crossing = adapt_sources(checked[C2H], checked[CDC], width)
    sources = (output / "c2h.sv", output / "crossing.sv")
    for path, data in zip(sources, (engine, crossing), strict=True):
        path.write_bytes(data)
    top = "c2h_burst_width_tb"
    obj = output / "obj"
    with (output / "build.log").open("wb") as log:
        subprocess.run([tool, "--binary", "--timing", "--assert", "-j", "1", "-Wno-fatal", "--top-module", top,
                        f"-GREAD_BEATS={width}", "--Mdir", obj, control / MEM, control / FIFO, *sources, BENCH],
                       env=environment, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=180)
    log_path = output / "replay.log"
    with log_path.open("wb") as log:
        subprocess.run([obj / f"V{top}", f"+pcm={fixture}"], env=environment,
                       stdout=log, stderr=subprocess.STDOUT, check=True, timeout=120)
    transcript = log_path.read_text()
    pass_marker = f"C2H_WIDTH_PASS beats={width} tails=9 malformed=1 owner_loss=1"
    if transcript.count(pass_marker) != 1:
        raise ValueError("C2H regression did not pass its tail and fault cases")
    rows = []
    for line in re.findall(r"^C2H_WIDTH_PCM .+$", transcript, re.M):
        row = {key: int(value) for key, value in re.findall(r"([a-z_]+)=(\d+)", line)}
        if row["beats"] != width or row["max_burst"] != width or row["bytes"] != fixture.stat().st_size:
            raise ValueError("C2H result did not cover the exact PCM packet and full burst width")
        row["effective_payload_bytes_per_second"] = row["bytes"] * 250_000_000 / row["cycles"]
        rows.append(row)
    if tuple(row["latency"] for row in rows) != LATENCIES:
        raise ValueError("missing measured C2H memory latency")
    return {"sources": {C2H: digest(engine), CDC: digest(crossing)}, "measurements": rows,
            "test_transcript_sha256": digest(log_path.read_bytes()), "coverage": pass_marker}


def phase_stats(log, result, input_bytes, output_bytes):
    pattern = (r"^PCM_NATIVE_PACED sequence=(\d+) scheduled_release_ns=(\d+) upload_started_ns=(\d+) "
               r"uploaded_ns=(\d+) submitted_ns=(\d+) fenced_ns=(\d+) host_complete_ns=(\d+)$")
    rows = [tuple(map(int, row)) for row in re.findall(pattern, log, re.M)]
    if ([row[0] for row in rows] != list(range(result["frames"])) or
            [[row[1], row[6]] for row in rows] != result["release_and_completion_times_ns"]):
        raise ValueError("incomplete or out-of-order C8 phase trace")
    intervals = {"h2c": [row[3] - row[2] for row in rows],
                 "codec_and_output_write_fence": [row[5] - row[4] for row in rows],
                 "result_read_and_c2h_ack": [row[6] - row[5] for row in rows]}
    metrics = {phase: {"median_ns": median(samples), "maximum_ns": max(samples)}
               for phase, samples in intervals.items()}
    for phase, byte_count in (("h2c", input_bytes), ("result_read_and_c2h_ack", output_bytes)):
        metrics[phase].update(payload_bytes=byte_count,
                              effective_payload_bytes_per_second=byte_count * 1e9 / sum(intervals[phase]))
    transport, = re.findall(r"^P4_MODEL_TRANSPORT (.+)$", log, re.M)
    metrics["native_transport"] = {key: int(value) for key, value in re.findall(r"([a-z0-9_]+)=(\d+)", transport)}
    return metrics


def board_phases(path, fixture):
    result = json.loads((path / "result.json").read_text())
    oracle = json.loads((fixture / "result.json").read_text())
    packets = json.loads((fixture / "input-manifest.json").read_text())
    if (result["base_id"] != C8 or result["frames"] != 135
            or result["capture_sha256"] != oracle["hevc"]["elementary_sha256"]):
        raise ValueError("expected the exact full C8 replay and scaler-derived oracle")
    return phase_stats((path / "replay.log").read_text(), result,
                       sum(row["input_bytes"] for row in packets["frames"]),
                       sum(row["bytes"] for row in oracle["hevc"]["frames"]))


def compare_joined(control, candidate, output):
    summary = json.loads((HERE.parent / "board.json").read_text())
    fixture = summary["routes"]["p4"]
    counts = (fixture["proof"]["frames"], fixture["proof"]["distinct_source_pictures"])
    inputs = summary["source_packets"] * (counts[0] // counts[1])
    outputs = fixture["encoded_oracles"]["frames"] * (counts[0] // counts[1])
    result_fields = ("base_id", "candidate_preparation_sha256", "model_testbench_sha256",
                     "fps_first_to_last", "worst_release_to_host_ns", "release_and_completion_times_ns")
    cases = {}
    for width, run in ((8, control), (16, candidate)):
        proof_bytes = (run / "result.json").read_bytes()
        proof = json.loads(proof_bytes)
        trace = (run / "replay.log").read_bytes()
        if (proof["physical_hardware"] is not False or proof["route"] != "p4" or
                (proof["frames"], proof["distinct_source_pictures"]) != counts or
                proof.get("result_read_burst_beats", 8) != width or proof["misses_50ms"] != 0 or
                proof["submitted_packet_sha256"] != [row["sha256"] for row in inputs] or
                any(proof[key] != fixture["proof"][key] for key in ("capture_sha256", "stock_decoder_i420_sha256")) or
                digest((run / "capture.hevc").read_bytes()) != proof["capture_sha256"]):
            raise ValueError(f"unverified {width}-beat original Blackmagic replay")
        phases = phase_stats(trace.decode(), proof, sum(row["bytes"] for row in inputs),
                             sum(row["bytes"] for row in outputs))
        transport = phases["native_transport"]
        expected_reads = sum((row["bytes"] + 32 * width - 1) // (32 * width) for row in outputs)
        if (transport["c2h_reads"] != expected_reads or
                transport["c2h_beats"] != sum((row["bytes"] + 31) // 32 for row in outputs) or
                transport["c2h_eight" if width == 8 else "c2h_full"] == 0):
            raise ValueError(f"unexpected {width}-beat native DDR read trace")
        cases[str(width)] = {**{key: proof[key] for key in result_fields}, "phases": phases,
                              "replay_result_sha256": digest(proof_bytes), "replay_trace_sha256": digest(trace)}
    if cases["8"]["base_id"] != C8 or cases["16"]["base_id"] == C8:
        raise ValueError("expected the C8 control and a distinct 16-beat candidate")
    receipt = {"scope": "joined P4 board-top RTL replay of original compressed ProRes LT over modeled PCIe and DDR",
               "physical_hardware": False, "frames": counts[0], "distinct_source_pictures": counts[1],
               "misses_50ms": 0, "capture_sha256": fixture["proof"]["capture_sha256"],
               "stock_decoder_i420_sha256": fixture["proof"]["stock_decoder_i420_sha256"],
               "original_packet_sha256": [row["sha256"] for row in summary["source_packets"]], "variants": cases}
    with output.open("x") as stream:
        stream.write(json.dumps(receipt, indent=2) + "\n")
    print(output)


def compare(args):
    _, checked = checked_deck(args.control, C8)
    helper = run_path(str(HERE.parents[1] / "hevc-native-replay/replay.py"))
    tool = helper["resolve_tool"](args.verilator)
    environment = helper["verilator_environment"](tool)
    fixture = args.fixture / "frame-0.hevc"
    oracle = json.loads((args.fixture / "result.json").read_text())["hevc"]["frames"][0]
    if (fixture.stat().st_size != oracle["bytes"] or oracle["sha256"] != PCM_SHA
            or digest(fixture.read_bytes()) != PCM_SHA):
        raise ValueError("expected the first exact original-camera HEVC oracle packet")
    phases = board_phases(args.board_replay, args.fixture)
    args.output.mkdir()
    results = {width: measure(checked, args.control, fixture, args.output / str(width), tool, environment, width)
               for width in WIDTHS}
    receipt = {"scope": "isolated C8 result-download burst width comparison with modeled PCIe TX and DDR",
               "physical_hardware": False, "base_id": C8, "codec_oracle_packet_sha256": oracle["sha256"],
               "testbench_sha256": digest(BENCH.read_bytes()), "core_clock_mhz": 250, "ddr_clock_mhz": 200,
               "width_sweep": results, "full_c8_board_top_model_phases": phases}
    (args.output / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(args.output / "result.json")


def checked_width_changes(fit, proof):
    if (proof["base_id"] != C8 or proof["codec_oracle_packet_sha256"] != PCM_SHA
            or proof["testbench_sha256"] != digest(BENCH.read_bytes())):
        raise ValueError("the burst-width comparison is not bound to the exact C8 test")
    updated = adapt_sources(fit[C2H], fit[CDC], 16)
    changes = dict(zip((C2H, CDC), updated, strict=True))
    source_hashes = {name: digest(data) for name, data in changes.items()}
    measured = proof["width_sweep"]
    if (measured["8"]["sources"] != {name: digest(fit[name]) for name in changes}
            or measured["16"]["sources"] != source_hashes
            or measured["16"]["coverage"] != "C2H_WIDTH_PASS beats=16 tails=9 malformed=1 owner_loss=1"
            or tuple(row["latency"] for row in measured["16"]["measurements"]) != LATENCIES):
        raise ValueError("the eight- and sixteen-beat comparison does not bind the staged sources")
    return changes, {"result_read_burst_beats": 16, "p4_c2h_width_source_sha256": source_hashes}


def stage(control, receipt, output):
    proof = json.loads(receipt.read_text())
    decks = {name: checked_deck(control / name, C8) for name in ("model-project", "fit-project")}
    fit_plan, fit = decks["fit-project"]
    _, model = decks["model-project"]
    qsf = f"{PROJECT}.qsf"
    if set(model) != set(fit) or any(fit[path] != model[path] for path in fit if path != qsf):
        raise ValueError("C8 fit and model RTL differ")
    changes, identity_fields = checked_width_changes(fit, proof)
    identity = {**fit_plan["base_id_preimage"], "parent": C8, **identity_fields}
    print(write_decks(output, decks, changes, identity))


def main():
    parser = ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    sweep = actions.add_parser("compare")
    candidate = actions.add_parser("stage", help="prepare sealed model and fit sources from the isolated 16-beat comparison")
    joined = actions.add_parser("compare-joined", help="compare complete original-packet board-top replay traces")
    for command, names in ((sweep, ("control", "fixture", "board_replay", "output")),
                           (candidate, ("control", "receipt", "output")), (joined, ("control", "candidate", "output"))):
        for name in names:
            command.add_argument(name, type=lambda value: Path(value).resolve())
    sweep.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    if args.action == "compare":
        compare(args)
    elif args.action == "stage":
        stage(args.control, args.receipt, args.output)
    else:
        compare_joined(args.control, args.candidate, args.output)


if __name__ == "__main__":
    main()
