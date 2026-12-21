#!/usr/bin/env python3
"""Measure two 1080p PCM output slots with a paced ProRes camera fixture."""
import argparse
import json
import os
from pathlib import Path
import re
import runpy
import subprocess

from replay_prores_pcm import BUILD, DEC265, FFMPEG, HERE, OUTPUT_CAPACITY, TRANSCODER, avc_headers, digest, prepare_fixture, replace, replace_region, stage


def two_slots(directory, argv, hashes, build_sim):
    sources = directory / "sources"

    def revise(name, editor):
        path = sources / name
        path.write_text(editor(path.read_text()))
        hashes[str(path)] = digest(path)

    def output_stage(source):
        source = replace(source, "input logic [23:0] cmd_bytes, cmd_output_offset,",
                         "input logic [23:0] cmd_bytes,\n    input logic [24:0] cmd_output_offset,")
        source = replace(source, "output logic [23:0] done_output_offset,", "output logic [24:0] done_output_offset,")
        source = replace(source, "logic [23:0] output_offset[2];", "logic [24:0] output_offset[2];")
        source = replace_region(source, "    localparam logic [23:0] OUTPUT0", "    localparam logic [7:0]",
                                "    localparam logic [24:0] OUTPUT0=25'h1000000, OUTPUT1=25'h1500000;\n")
        source = replace_region(source, "    assign valid_range = ", "    wire slot_available",
                                "    assign valid_range = cmd_output_offset == (cmd_slot ? OUTPUT1 : OUTPUT0);\n")
        return replace(source, "{9'd0,output_offset[source_slot]}", "{8'd0,output_offset[source_slot]}")

    def lane(_):
        module = (TRANSCODER / "codec/shared/prores_two_slot_lane.sv").read_text()
        module = replace(module, "module prores_two_slot_lane #(", "module prores_pcm_persona_lane #(")
        module = replace(module, "    av1_encoder_link.lane encoder_link,\n    output logic read_started, read_slot,\n", "")
        module = replace(module, "    localparam logic [23:0] SLOT_SIZE = 24'h400000, OUTPUT_OFFSET = 24'hb40000;",
                         "    localparam logic [23:0] SLOT_SIZE = 24'h400000;\n"
                         "    localparam logic [24:0] OUTPUT0 = 25'h1000000, OUTPUT1 = 25'h1500000;")
        module = replace(module, "    logic [1:0] phase;\n", "")
        module = replace(module, "stage_done_slot, reset_context;", "stage_done_slot;")
        module = replace(module, "logic [16:0] stage_bytes;", "logic [22:0] stage_bytes;")
        module = replace(module, "logic [23:0] slot_offset, output_offset;", "logic [23:0] slot_offset;\n    logic [24:0] output_offset;")
        module = replace(module, "assign output_offset = OUTPUT_OFFSET + slot_offset;",
                         "assign output_offset = slot ? OUTPUT1 : OUTPUT0;")
        module = replace(module, "{40'd0, output_offset}", "{39'd0, output_offset}")
        module = replace(module, "command.output_capacity >= 65536", f"command.output_capacity >= 32'h{OUTPUT_CAPACITY:x}")
        module = replace(module, "    assign reset_context = accept && force_keyframe && descriptor_valid && phase != 0;\n", "")
        module = replace(module, "{15'd0, stage_bytes}", "{9'd0, stage_bytes}")
        module = replace(module, "stage_status == 0 && phase == 0;", "stage_status == 0;")
        module = replace(module, "            phase <= 0;\n", "")
        module = replace_region(module, "            if (stage_done) begin", "        end\n    end\n",
                                "            if (stage_done && stage_status != 0) busy[stage_done_slot] <= 0;\n")
        module = replace(module, "    prores_av1_output_stage_shared stage (", "    prores_pcm_output_stage stage (")
        module = replace(module, ".recovery_required, .encoder_link, .reset_context,", ".recovery_required,")
        module = replace(module, "output_offset : 24'd0", "output_offset : 25'd0")
        return replace(module, ".scale_slot(), .read_started, .read_slot,", ".scale_slot(), .read_started(), .read_slot(),")

    def top(source):
        source = replace(source, "    output logic [7:0] status,", "    output logic [7:0] status,\n"
                         "    output logic [1:0] lease_mask,\n    output logic decode_trigger, decode_slot,")
        source = replace(source, "use_wrong_address ? DDR_BASE + 64'd32 : DDR_BASE, DDR_BASE + 64'hb40000,",
                         "DDR_BASE + (sequence_id[0] ? 64'h400000 : 64'd0) + (use_wrong_address ? 64'd32 : 64'd0),\n"
                         "        DDR_BASE + (sequence_id[0] ? 64'h1500000 : 64'h1000000),")
        source = replace(source, "endmodule", """    assign lease_mask = lane.stage.output_leases;
    assign decode_trigger = lane.stage.decode_started;
    assign decode_slot = lane.stage.decode_slot;
endmodule""")
        return source

    def driver(source):
        source = replace(source, "constexpr uint64_t DdrCapacity = 0x01000000;", "constexpr uint64_t DdrCapacity = 0x03000000;")
        source = replace(source, "constexpr uint64_t OutputOffset = 0x00b40000;",
                         f"""constexpr uint64_t OutputOffset = 0x01000000;
constexpr uint64_t OutputCapacity = 0x{OUTPUT_CAPACITY:x};
uint64_t pcm_output(unsigned slot) {{ return OutputOffset + slot * 0x500000; }}""")
        source = replace(source, "    unsigned id;\n    uint64_t at;\n};",
                         "    unsigned id;\n    uint64_t at;\n    uint64_t offset;\n};")
        source = replace(source, "aw->id, memory_cycles + 16", "aw->id, memory_cycles + 16, aw->offset")
        source = replace(source, "    uint64_t first_hd_request = 0;",
                         "    std::array<uint64_t, 2> first_hd_request{}, observed_decode{};")
        source = replace_region(source, "    void run(const Picture& frame,", "private:\n    Vprores_lane_sim dut;",
                                (HERE / "pcm_two_slot_trial.inc").read_text() + "\n")
        source = replace(source, "        if (dut.arvalid && dut.arready && dut.arid == 2 && !first_hd_request)\n"
                         "            first_hd_request = codec_cycles;",
                         """        if (dut.arvalid && dut.arready && dut.arid == 2) {
            const unsigned slot = (dut.araddr - DdrBase) >= HdOffset + 0x400000;
            if (!first_hd_request[slot]) first_hd_request[slot] = codec_cycles;
        }""")
        source = replace(source, "        dut.reset = 1;\n", """        dut.reset = 0;
        dut.eval();
        dut.reset = 1;
        dut.eval();
""")
        source = replace(source, "    void memory_edge() {\n", """    void memory_edge() {
        if (dut.reset) {
            dut.awready = dut.wready = dut.arready = dut.rvalid = dut.bvalid = 0;
            dut.memory_clk = 1;
            dut.eval();
            dut.memory_clk = 0;
            dut.eval();
            ++memory_cycles;
            return;
        }
""")
        source = replace(source, '"persona issued an invalid DDR operation"',
                         '"persona DDR address " + std::to_string(address) + " with beats " + std::to_string(beats)')
        start = source.index("#ifdef HAWKEYE_TEST_SWITCH\n    simulation.run", source.index("    Test simulation;"))
        end = source.index('    std::cout << "CODEC_PERSONA_LANE',start)
        return source[:start] + "    simulation.paced(frames, capture);\n" + source[end:]

    revise("prores_pcm_output_stage.sv", output_stage)
    revise("prores_pcm_persona_lane.sv", lane)
    revise("prores_lane_sim.sv", top)
    revise("prores_lane_sim.cpp", driver)
    tool = Path(argv[0])
    env = os.environ.copy()
    env.setdefault("VERILATOR_ROOT", str(tool.parents[1] / "share/verilator"))
    env.setdefault("VERILATOR_BIN", "../../bin/verilator_bin")
    if build_sim:
        with (directory / "build.log").open("w") as log:
            subprocess.run(argv, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)


def high_detail(directory, codec):
    # Materialize the same 1080p encoder ROMs used by the camera replay.
    prepare_fixture(directory, codec, "prores")
    fixture = BUILD / "hawkeye-codec/detail-full"
    reference = runpy.run_path(str(TRANSCODER / "hevc/replay_pcm.py"))
    raw = fixture / "scaled.i420"
    nv12 = fixture / "scaled.nv12"
    comparison = json.loads((BUILD / "hawkeye-integration/four-workers-detail-125/result.json").read_text())
    if digest(nv12) != comparison["scaled_nv12_sha256"]:
        raise ValueError("The independent detailed NV12 oracle changed")
    avc = avc_headers(directory / "avc_intra_pcm_headers.svh")
    if codec == "hevc":
        header = bytes.fromhex((directory / "header.hex").read_text())
        prefixes = [bytes.fromhex(line) for line in (directory / "prefixes.hex").read_text().splitlines()]
    output = directory / ("detail-oracle.hevc" if codec == "hevc" else "detail-oracle.h264")
    frame_bytes = 1920 * 1080 * 3 // 2
    rows = (fixture / "cases.txt").read_text().splitlines()
    cases = directory / "cases.txt"
    with cases.open("w") as table, output.open("wb") as encoded, raw.open("rb") as pictures:
        for index, row in enumerate(rows):
            frame = pictures.read(frame_bytes)
            if len(frame) != frame_bytes:
                raise ValueError("Detailed fixture is truncated")
            cells = reference["to_ctus"](frame)
            units = [cells[i:i + 384] for i in range(0, len(cells), 384)]
            if codec == "hevc":
                body = b"".join(prefixes[min(63, i)] + unit for i, unit in enumerate(units))
                coded = header + reference["escape"](body + reference["END"])
            else:
                body = b"\x0d\x00".join(units)
                coded = avc[index & 1] + reference["escape"](body + b"\x80")
            encoded.write(coded)
            print(*row.split()[:-1], len(coded), file=table)
        if pictures.read(1):
            raise ValueError("The detailed I420 fixture has extra pictures")
    return cases, output, digest(raw)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--codec", choices=("hevc", "avc"), default="hevc")
    parser.add_argument("--fixture", choices=("held-out", "detail"), default="held-out")
    parser.add_argument("--base", type=Path)
    parser.add_argument("--stage-only", action="store_true")
    parser.add_argument("--encoder-snapshot", type=Path, default=BUILD / "hawkeye-codec/pcm-1080p-verified-snapshot")
    args = parser.parse_args()
    directory = args.output.resolve()
    directory.mkdir(parents=True)
    if args.fixture == "detail":
        cases, oracle, decoded_sha = high_detail(directory, args.codec)
    else:
        cases, oracle, decoded_sha = prepare_fixture(directory, args.codec, "prores")
    base = args.base or BUILD / ("hawkeye-integration/four-workers" if args.fixture == "detail" else
                                 "hawkeye-integration/skip-headers")
    command, hashes = stage(base.resolve(), directory, args.codec, 8, 8000, build_sim=False,
                            encoder_snapshot=args.encoder_snapshot.resolve())
    two_slots(directory, command, hashes, build_sim=not args.stage_only)
    if args.stage_only:
        rtl_sources = {path: sha for path, sha in hashes.items() if Path(path).suffix in (".sv", ".v") and
                       Path(path).name not in ("prores_lane_sim.sv", "prores_concurrent_h2d_test_top.sv",
                                               "pcm_codec_lane_control.sv")}
        manifest = {"top_module": "prores_pcm_persona_lane", "sources": rtl_sources,
                    "include_path": str(directory), "descriptor_input_max_bytes": 0x3FFF80,
                    "descriptor_output_capacity_bytes": OUTPUT_CAPACITY,
                    "input_offsets": [0, 0x400000], "hd_offsets": [0x800000, 0xC00000],
                    "output_offsets": [0x1000000, 0x1500000], "ddr_aperture_bytes": 0x3000000,
                    "fixture_table": str(cases), "bitstream_oracle": str(oracle)}
        (directory / "stage-sources.json").write_text(json.dumps(manifest, indent=2) + "\n")
        print(directory / "stage-sources.json")
        return
    capture = directory / ("capture.hevc" if args.codec == "hevc" else "capture.h264")
    invocation = [str(directory / "obj/Vprores_lane_sim"), str(cases), str(oracle), str(capture)]
    with (directory / "replay.log").open("w") as log:
        subprocess.run(invocation, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=1200)
    if capture.read_bytes() != oracle.read_bytes() * 2:
        raise ValueError("Paced PCM output differs from the independent staged oracle")
    reconstruction = directory / "ffmpeg.i420"
    subprocess.run([str(FFMPEG), "-nostdin", "-v", "error", "-xerror", "-i", str(capture),
                    "-pix_fmt", "yuv420p", "-f", "rawvideo", str(reconstruction)], check=True)
    raw = reconstruction.read_bytes()
    expected_bytes = 6 * 1920 * 1080 * 3 // 2
    if len(raw) != 2 * expected_bytes or raw[:expected_bytes] != raw[expected_bytes:]:
        raise ValueError("Decoded fixture repetition changed reconstruction")
    first = directory / "ffmpeg-first.i420"
    first.write_bytes(raw[:expected_bytes])
    if digest(first) != decoded_sha:
        raise ValueError("Paced PCM reconstruction changed")
    if args.codec == "hevc":
        second = directory / "libde265.i420"
        with (directory / "libde265.log").open("w") as log:
            subprocess.run([str(DEC265), "-q", "-t", "1", "-o", str(second), str(capture)],
                           stdout=log, stderr=subprocess.STDOUT, check=True)
        if digest(second) != digest(reconstruction):
            raise ValueError("Independent HEVC reconstruction differs")
    trace = (directory / "replay.log").read_text().splitlines()

    def row(line):
        return {key: int(value) for key, value in re.findall(r"(\w+)=(\d+)", line)}

    frames = [row(line) for line in trace if line.startswith("frame=")]
    stats = next(row(line) for line in trace if line.startswith("PCM_PACED_PASS"))
    if len(frames) != stats["frames"] or stats["frames"] != 12:
        raise ValueError("Paced PCM accounting is incomplete")
    receipt = {"scope": "Two-slot ProRes to PCM, preloaded compressed input and simulated fenced DDR output",
               "codec": args.codec, "fixture": args.fixture, "rate_fps": 32, "clock_model_mhz": {"codec": 125, "ddr": 200},
               "playout_deadline_ms": 50, "simulated_output_hold_ms": 1.6, "unique_pictures": 6,
               "first_to_last_fps": (len(frames) - 1) * 125e6 / (frames[-1]["fence"] - frames[0]["fence"]),
               "worst_arrival_to_output_ms": max(frame["fence"] - frame["arrival"] for frame in frames) / 125000,
               "worst_admission_to_hd_read_ms": max(frame["coding_unit"] - frame["admitted"] for frame in frames) / 125000,
               "worst_reader_to_fence_ms": max(frame["fence"] - frame["coding_unit"] for frame in frames) / 125000,
               "capture_sha256": digest(capture), "reconstruction_sha256": digest(reconstruction),
               "picture_receipts": frames, "pace": stats, "build": command, "sources": hashes, "run": invocation}
    (directory / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(directory / "result.json", flush=True)


if __name__ == "__main__":
    main()
