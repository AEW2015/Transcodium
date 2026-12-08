#!/usr/bin/env python3
"""Measure the P1 stripe model with the verified 256-byte P4 upload path."""

import argparse
import json
from pathlib import Path
import re
import sys


HERE = Path(__file__).resolve().parent
STRIPE = HERE.parents[1] / "transcoder/av1/mode/p1_stripe"
sys.path.insert(0, str(STRIPE))
from replay_p1_stripe import BOARD, ORIGINAL, native_proof, model_sources, score, split_oracle  # noqa: E402
from stage_p1_stripe import DECKS, PROJECT, QSF, replace, sha  # noqa: E402
from stage_progressive_p1 import FENCES, progressive_sources  # noqa: E402


DMA = "prepared/native_dma/hawkeye_dma_h2c.sv"
GATE = "codec-rtl/frame_gate_two_slots.sv"
LANE = "codec-rtl/prores_two_slot_lane.sv"
SCALER = "codec-rtl/prores_memory_scale.sv"
PARENT = "8ad1ec6d3c60110c457d59de9929ac1e67e32cb141a4070be4f37381652df29e"
DONOR = "6994b4ae8414fadcac65cc9b463112ec001d8a3c880e38deb0fee3a63ef08eb4"
DONOR_UPLOAD = "2722e84f850e3cf89f2fd00b8abb6e6e316383729250a20cdd57fd14c0eb24fa"


def upload_source(path):
    source = path.read_bytes()
    if sha(source) != DONOR_UPLOAD:
        raise ValueError("expected the verified P4 256-byte upload source")
    text = replace(source.decode(), "    output logic read_valid,", "    output logic read_valid, read_data_offer,")
    text = replace(text, "    wire online = link_up && bus_master && config_valid && requester_id == request_id;",
                   "    wire configured_owner = bus_master && config_valid && requester_id == request_id;\n"
                   "    wire online = link_up && configured_owner;")
    text = replace(text, "    assign read_valid = state == REQUEST && online && watchdog != WATCH_BITS'(COMPLETION_TIMEOUT);",
                   "    assign read_data_offer = state == REQUEST && configured_owner && watchdog != WATCH_BITS'(COMPLETION_TIMEOUT);\n"
                   "    assign read_valid = link_up && read_data_offer;")
    return text.encode()


def stage(control, donor, output, independent_intra=False, progressive_scaler=False):
    from runpy import run_path

    verify = run_path(str(HERE / "audit_timing.py"))["verify_sources"]
    if verify(donor, "p4") != DONOR:
        raise ValueError("wrong source-pinned P4 deck")
    for kind in DECKS:
        if verify(control / kind, "p1") != PARENT:
            raise ValueError("wrong source-pinned P1 stripe deck")
    variants = {DMA: upload_source(donor / DMA)}
    if independent_intra:
        model = control / DECKS[1]
        gate = (model / GATE).read_text()
        lane = (model / LANE).read_text()
        if "assign result.keyframe = result.status == FRAME_OK;" not in lane or ".reset_context(1'b0)" not in lane:
            raise ValueError("early keyframe admission requires the independently coded all-intra lane")
        variants[GATE] = replace(gate, "slot_free[command_slot] && !(|keys);",
                                 "slot_free[command_slot] &&\n"
                                 "                           (!(|keys) || (command.random_access && command.input_length != 0));").encode()
        variants[LANE] = replace(lane, "!busy[slot] && (!force_keyframe || quiesced);", "!busy[slot];").encode()
    identity = {"parent": PARENT, "donor": DONOR, "h2c_sha256": sha(variants[DMA]), "minimum_read_request_bytes": 256}
    if independent_intra:
        identity["independent_intra"] = {name: sha(variants[name]) for name in (GATE, LANE)}
    if progressive_scaler:
        changes = progressive_sources(control / DECKS[1])
        identity["progressive_scaler"] = {name: sha(data) for name, data in changes.items()}
        variants.update(changes)
    base = sha(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode())
    for kind in DECKS:
        original, deck = control / kind, output / kind
        prep = json.loads((original / "preparation.json").read_text())
        for name, expected in prep["direct_files"].items():
            source = (original / name).read_bytes()
            if name == QSF and sha(source) != expected:
                source = b"".join(line for line in source.splitlines(keepends=True)
                                   if not line.startswith(b"set_global_assignment -name LAST_QUARTUS_VERSION "))
            if sha(source) != expected:
                raise ValueError(f"source changed during staging: {name}")
            if name in variants:
                source = variants[name]
            elif name == QSF and progressive_scaler:
                marker = 'set_global_assignment -name SDC_FILE "codec_fit.sdc"\n'
                source = replace(source.decode(), marker,
                                 f'set_global_assignment -name SYSTEMVERILOG_FILE "{FENCES}"\n' + marker).encode()
            elif name == f"{PROJECT}.sv":
                source = replace(source.decode(), PARENT, base).encode()
            path = deck / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(source)
            prep["direct_files"][name] = sha(source)
        if progressive_scaler:
            (deck / FENCES).write_bytes(variants[FENCES])
            prep["direct_files"][FENCES] = sha(variants[FENCES])
        prep.update(expected_base_id=base, predecessor_base_id=PARENT, base_id_preimage=identity,
                    minimum_configured_read_request_bytes=256)
        (deck / "preparation.json").write_text(json.dumps(prep, indent=2) + "\n")
    return output / DECKS[1]


def wide_bench(text):
    text = replace(text, "dwords > 32 || (dwords & 7) != 0", "dwords > 64 || (dwords & 7) != 0 ||\n"
                   "                            int'(address[7:0]) + 4*dwords > 256")
    text = replace(text, "    task automatic host_completion(input read_request_t request);",
                   "    task automatic host_completion_part(input read_request_t request, input int offset, input int part_bytes);")
    text = replace(text, "origin = int'(request.address - HOST_INPUT);\n        bytes_left = int'(request.dwords) * 4;",
                   "origin = int'(request.address - HOST_INPUT) + offset;\n        bytes_left = part_bytes;")
    text = replace(text, "completion[31:0] = {8'h4a, 14'd0, request.dwords};\n        completion[43:32] = 12'(bytes_left);\n"
                   "        completion[67:64] = request.address[3:0];\n        completion[70:68] = request.address[6:4];",
                   "completion[31:0] = {8'h4a, 14'd0, 10'(part_bytes / 4)};\n"
                   "        completion[43:32] = 12'(int'(request.dwords) * 4 - offset);\n"
                   "        completion[70:64] = request.address[6:0] + 7'(offset);")
    return replace(text, "    initial begin : host_responder", """    task automatic host_completion(input read_request_t request);
        int total, first;
        total = 4 * int'(request.dwords);
        first = 128 - int'(request.address[6:0]);
        if (first > total) first = total;
        host_completion_part(request, 0, first);
        if (first < total && !wrong_completion)
            host_completion_part(request, first, total - first);
    endtask

    initial begin : host_responder""")


def surface_fences(trace, count=6):
    fences = {}
    for sequence, stripe, lines, stamp in re.findall(
        r"^PRORES_STRIPE_FENCED sequence=(\d+) stripe=(\d+) lines=(\d+) ns=(\d+)$", trace, re.M
    ):
        key = int(sequence), int(stripe)
        if key in fences:
            raise ValueError(f"duplicate scaler stripe fence {key}")
        fences[key] = int(lines), int(stamp)
    surfaces = [(int(seq), int(stamp)) for seq, stamp in re.findall(
        r"^PRORES_STRIPE_SURFACE sequence=(\d+) ns=(\d+)$", trace, re.M
    )]
    if [seq for seq, _ in surfaces] != list(range(count)):
        raise ValueError(f"expected {count} ordered, fenced scaler surfaces")
    return [{
        "sequence_id": seq,
        "complete_surface_ns": stamp,
        "stripe_fence_ns": [fences[seq, stripe][1] for stripe in range(17)],
    } for seq, stamp in surfaces]


def fault_overlay(project, output):
    scaler = (project / SCALER).read_text()
    scaler = replace(scaler, "    response_t c_response, p_response;",
                     "    response_t c_response, p_response;\n"
                     "    logic [1:0] native_bresp;\n"
                     "    assign c_response.bresp = $root.hawkeye_pio_replay_tb.inject_scaler_bresp ?\n"
                     "                              2'b10 : native_bresp;")
    scaler = replace(scaler, ".c_bresp(c_response.bresp),", ".c_bresp(native_bresp),")
    overlay = output / "prores_memory_scale.sv"
    overlay.write_text(scaler)
    return overlay


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("control", "donor", "packets", "av1_oracle", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--independent-intra", action="store_true")
    parser.add_argument("--progressive-scaler", action="store_true")
    parser.add_argument("--profile-surface-fences", action="store_true")
    parser.add_argument("--provisional-fault", action="store_true")
    args = parser.parse_args()
    if args.progressive_scaler and not args.independent_intra:
        parser.error("--progressive-scaler requires --independent-intra")
    if args.provisional_fault and not args.progressive_scaler:
        parser.error("--provisional-fault requires --progressive-scaler")
    args.output.mkdir(mode=0o700)
    project = stage(args.control, args.donor, args.output / "candidate", args.independent_intra, args.progressive_scaler)
    oracle = args.output / "oracle"
    oracle.mkdir()
    split_oracle(args.av1_oracle, oracle)
    route, original_testbench = native_proof(project)
    testbench = wide_bench(original_testbench)
    if args.provisional_fault:
        hook = (HERE / "p1_provisional_fault.svh").read_text()
        testbench = replace(testbench, "    task automatic replay_paced;", hook + "\n    task automatic replay_paced;")
        testbench = replace(testbench, "        replay_paced();", "        reject_provisional_surface();\n"
                            "        $fclose(capture_fd);\n        $finish;\n        disable scenario;")
    if args.profile_surface_fences:
        testbench += "\n" + (HERE / "p1_surface_fence_probe.sv").read_text()
    proof = {**route["proof"], "model_testbench_sha256": sha(testbench.encode())}
    fixture, header = BOARD["stage"](ORIGINAL, {**route, "proof": proof}, args.packets, oracle, args.output)
    (args.output / "fixed_hevc_fixture.svh").write_text(header)
    bench = args.output / "board_tb.sv"
    bench.write_text(testbench)
    helper = BOARD["HELPER"]
    tool = helper["resolve_tool"](args.verilator)
    obj, common = args.output / "obj", BOARD["COMMON"] / "rtl"
    sources = list(model_sources(project))
    if args.provisional_fault:
        overlay = fault_overlay(project, args.output)
        sources[sources.index(str((project / SCALER).resolve()))] = overlay
    command = [tool, "--binary", "-j", "1", "--Mdir", obj, "--output-split", "10000", "-CFLAGS", "-O2",
               "--timing", "--assert", "-Wno-fatal", "--top-module", "hawkeye_pio_replay_tb", f"-I{args.output}",
               *sources, common / "ip_model.sv", common / "memory.sv", common / "arria10_pr_avmm_bfm.sv", bench]
    helper["run_logged"](command, project, args.output / "build.log", helper["verilator_environment"](tool))
    capture, trace = args.output / "capture.obu", args.output / "replay.log"
    helper["run_logged"]([obj / "Vhawkeye_pio_replay_tb", f"+fixture={fixture}", f"+capture={capture}",
                          "+pace-ns=31250000", "+timeout-ns=420000000"], project, trace)
    transcript = trace.read_text()
    if args.provisional_fault:
        if not re.search(r"^HAWKEYE_PROVISIONAL_SURFACE_REJECTED source=f2 completion=b2 bytes=0$", transcript, re.M) or capture.stat().st_size:
            raise ValueError("the negative replay did not reject the provisional scaler surface")
        result = {"scope": "P1 progressive-scaler RTL rejected a post-first-stripe AXI write fault",
                  "physical_hardware": False, "base_id": proof["base_id"],
                  "model_testbench_sha256": proof["model_testbench_sha256"],
                  "fault_overlay_sha256": sha(overlay.read_bytes()),
                  "source_status": "f2", "completion_status": "b2", "output_bytes": 0}
        (args.output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
        return
    result = score(proof, trace, capture, args.ffmpeg, None)
    uploads = re.findall(r"^PRORES_DUPLEX_UPLOADED sequence=(\d+) bytes=\d+ ns=(\d+)$", transcript, re.M)
    if [int(sequence) for sequence, _ in uploads] != list(range(6)):
        raise ValueError("the model did not fence all six uploads in order")
    result["upload_fence_ns"] = [int(stamp) for _, stamp in uploads]
    result["minimum_configured_read_request_bytes"] = 256
    if args.independent_intra:
        result["independent_intra_admission"] = True
    if args.progressive_scaler:
        result["progressive_scaler_stripes"] = True
    if args.profile_surface_fences:
        result["surface_fences"] = surface_fences(transcript)
    (args.output / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
