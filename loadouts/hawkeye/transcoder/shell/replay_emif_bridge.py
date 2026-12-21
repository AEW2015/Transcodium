#!/usr/bin/env python3
"""Compare the codec memory oracle with and without HawkEye's native bridge."""

import argparse
import json
import os
from pathlib import Path
import re
import runpy
import subprocess

from prepare_codec_emif import AXI_PORTS, instance
from pr_manifest import digest


HERE = Path(__file__).resolve().parent
REPLAY = HERE.parent / "av1"
NATIVE_BASE = {256: 0, 512: 0x40000000}


def specialize_driver(out, frame_count, native_width):
    original = (REPLAY / "prores_lane_sim.cpp").read_text(encoding="utf-8")
    old = '''        memory_edge();
#ifdef HAWKEYE_TEST_SWITCH
        dut.memory_idle = reads.empty() && replies.empty() && !aw && !w;
#endif
        dut.clk = 1;
        dut.eval();
        memory_edge();
        dut.clk = 0;
        dut.eval();
        ++codec_cycles;'''
    new = '''        const auto edge = codec_cycles * 8000;
        while (memory_cycles * 5000 + 1250 < edge) memory_edge();
        dut.clk = 1;
        dut.eval();
        while (memory_cycles * 5000 + 1250 < edge + 4000) memory_edge();
        dut.clk = 0;
        dut.eval();
        ++codec_cycles;'''
    if original.count(old) != 1:
        raise ValueError("the oracle's original clock loop changed")
    validation = '    check(frames.size() == 6, "expected a six-picture ProRes replay");'
    if original.count(validation) != 1:
        raise ValueError("the oracle's original ProRes fixture validation changed")
    original = original.replace(validation, f'    check(frames.size() == {frame_count}, "unexpected replay picture count");')
    original = original.replace('    Test simulation;\n', '    std::cout << std::unitbuf;\n    Test simulation;\n')
    if native_width:
        original = original.replace("constexpr uint64_t DdrBase = 0x02000000;",
                                    f"constexpr uint64_t DdrBase = 0x{NATIVE_BASE[native_width]:08x};")
        func_start = original.index("    void memory_edge() {\n")
        func_end = original.index("\n    void step() {\n", func_start)
        native_edge = (HERE / "native_memory_edge.inc").read_text(encoding="utf-8")
        original = (original[:func_start] + f"    static constexpr unsigned NativeBytes = {native_width // 8};\n" +
                    native_edge + original[func_end:])
        drain_check = "reads.empty() && replies.empty() && !aw && !w && !dut.recovery_required"
        if original.count(drain_check) != 1:
            raise ValueError("the oracle's AXI fence check changed")
        original = original.replace(drain_check, "reads.empty() && native_writes.empty() && !dut.recovery_required")
    driver = out / "prores_lane_sim.cpp"
    driver.write_text(original.replace(old, new), encoding="utf-8")
    return driver


def native_wrapper(out, mode, posted_writes, native_width, write_batch, read_window, interleave):
    original = (REPLAY / "prores_lane_sim.sv").read_text(encoding="utf-8")
    inner = original.replace("module prores_lane_sim (", "module prores_lane_sim_inner (", 1)
    memory_base = NATIVE_BASE.get(native_width, 0x02000000)
    inner = inner.replace("64'h2000000;", f"64'h{memory_base:08x};", 1)
    inner = inner.replace("    input logic [255:0] rdata\n", "    input logic [255:0] rdata,\n"
                        "    input logic [1:0] bresp, rresp\n", 1)
    inner = inner.replace(".bresp(2'd0)", ".bresp").replace(".rresp(2'd0)", ".rresp")
    frame_signals = """clk memory_clk reset command_valid command_ready sequence_id input_length use_wrong_address
                       force_keyframe release_valid release_sequence result_valid keyframe quiesced recovery_required
                       result_sequence output_length status""".split()
    link = {name: name for name in frame_signals}
    link.update({name: f"lane_{name}" for name in AXI_PORTS})
    bridge = {name: f"lane_{name}" for name in AXI_PORTS}
    mem_width = native_width or 256
    mem_address = 25 if mem_width == 256 else 26
    amms = {"amm_read": "", "amm_write": "", "amm_ready": "", "amm_readdatavalid": "", "amm_burstcount": "[6:0] ",
            "amm_address": f"[{mem_address - 1}:0] ", "amm_writedata": f"[{mem_width - 1}:0] ",
            "amm_readdata": f"[{mem_width - 1}:0] ", "amm_byteenable": f"[{mem_width // 8 - 1}:0] "}
    transactor = {name: name for name in AXI_PORTS if name not in {"bresp", "rresp"}}
    bridge.update({"clk": "memory_clk", "reset_n": "!reset", "calibrated": "1'b1", "idle": ""})
    transactor.update({"clk": "memory_clk", "reset_n": "!reset"})
    for name in amms:
        bridge[name] = name
        transactor[name] = name
    wires = "".join(f"    {decl.split(' ', 1)[1]} lane_{name};\n" for name, decl in AXI_PORTS.items())
    if native_width:
        incoming = {"amm_ready", "amm_readdatavalid", "amm_readdata"}
        data_ports = ",\n".join(f"    {'input' if name in incoming else 'output'} logic {width}{name}"
                               for name, width in amms.items())
        header = original.split("    output logic awvalid,", 1)[0] + data_ports + "\n);\n"
    else:
        header = original.split("\n);", 1)[0] + "\n);\n"
        wires += "".join(f"    wire {width}{name};\n" for name, width in amms.items())
    integrator = header + wires + instance("prores_lane_sim_inner", "codec", link)
    entity = "hawkeye_emif_batch" if mode.startswith("batch") else "hawkeye_emif_bridge"
    chunk = 8 if mode.endswith("burst") else 1
    batch = f", .DEPTH({write_batch})" if mode.startswith("batch") else ""
    window = f", .READ_WINDOW({read_window}), .INTERLEAVE_READS(1'b{int(interleave)})" if mode.endswith("window") else ""
    integrator += instance(entity, "real_bridge", bridge, f" #(.MEM_WIDTH({mem_width}), .MEM_ADDR_WIDTH({mem_address}), "
                           f".BANK_BASE(64'h{memory_base:08x}), .RANGE_SIZE(64'h0300_0000), .READ_CHUNK({chunk}){batch}{window})")
    if not native_width:
        integrator += instance("amm_axi_replay_bfm", "memory_oracle_transactor", transactor,
                               f" #(.POSTED_WRITES(1'b{int(posted_writes)}))")
    combined = out / "prores_lane_sim.sv"
    combined.write_text(inner + "\n" + integrator + "endmodule\n", encoding="utf-8")
    files = [combined, HERE / "hawkeye_emif_bridge.sv"]
    if not native_width:
        files.append(HERE / "amm_axi_replay_bfm.sv")
    if mode.startswith("batch"):
        files.append(HERE / "hawkeye_emif_batch.sv")
    if mode.endswith("window"):
        files.append(HERE / "hawkeye_emif_read_window.sv")
    if interleave:
        files.append(HERE / "hawkeye_emif_command_mux.sv")
    return files


def replay_input(source, out, fixture_name, requested_frames):
    if source.is_file():
        receipt = json.loads(source.read_text(encoding="utf-8"))
        if receipt["codec"] != "hevc":
            raise ValueError("a file input must be a successful HEVC lane receipt")
        if fixture_name or requested_frames:
            raise ValueError("a HEVC receipt already selects the fixture and frame count")
        cases, oracle = map(Path, receipt["run"][1:3])
        hashes = {Path(path): expected for path, expected in receipt["input_sha256"].items()}
        for path, expected in receipt["local_sources"].items():
            # This run supplies a new top and driver to model native DDR.
            if Path(path).name not in {"prores_lane_sim.sv", "prores_lane_sim.cpp"} and digest(Path(path)) != expected:
                raise ValueError(f"HEVC source receipt mismatch: {path}")
        options = receipt["build"]
        rtl = [Path(arg) for arg in options if Path(arg).suffix in (".sv", ".v")
               and Path(arg).name != "prores_lane_sim.sv"]
        flag_start = options.index("--top-module") + 2
        flag_end = next(index for index, arg in enumerate(options[flag_start:], flag_start)
                        if Path(arg).suffix in (".sv", ".v"))
        return (source, options, options[flag_start:flag_end], rtl, cases, oracle, hashes,
                len(cases.read_text(encoding="utf-8").splitlines()), receipt)

    build_input = source / "build-inputs.json"
    manifest = json.loads(build_input.read_text(encoding="utf-8"))
    sources = source / "sources"
    if {path.name: digest(path) for path in sources.iterdir()} != manifest["built_sources"]:
        raise ValueError("the codec replay source receipt no longer matches its source files")
    fixture = runpy.run_path(str(REPLAY / "replay_lane.py"))
    cases, oracle, hashes = fixture["fixture_inputs"]("prores", fixture_name or "held-out", out)
    frames = requested_frames or 6
    if frames < 6:
        limited_cases = out / "cases.txt"
        limited_cases.write_text("\n".join(cases.read_text(encoding="utf-8").splitlines()[:frames]) + "\n", encoding="utf-8")
        cases = limited_cases
    options = manifest["command"]
    top_option = options.index("--top-module") + 1
    rtl = [HERE.parent / "hawkeye_frame_pkg.sv", HERE.parent / "codec_lane_control.sv",
           HERE.parent / "prores_av1_persona_lane.sv"]
    rtl.extend(sources / Path(arg).name for arg in options[top_option + 1:] if Path(arg).suffix in (".sv", ".v"))
    return build_input, options, [], rtl, cases, oracle, hashes, frames, None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("codec", type=Path, help="ProRes build directory or HEVC result.json receipt")
    parser.add_argument("output", type=Path)
    parser.add_argument("--mode", choices=("direct", "native", "batch", "batch-burst", "batch-window"), required=True)
    parser.add_argument("--fixture", choices=("original", "held-out"))
    parser.add_argument("--frames", type=int, choices=range(1, 7))
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--posted-writes", action="store_true",
                        help="allow the native transactor to accept commands before the emulated AXI write response")
    parser.add_argument("--native-oracle", type=int, choices=(256, 512),
                        help="model the native EMIF command port with the selected data width")
    parser.add_argument("--write-batch", type=int, choices=(2, 4, 8, 16), default=8)
    parser.add_argument("--read-window", type=int, choices=(2, 4, 8, 16, 32), default=16)
    parser.add_argument("--interleave", action="store_true")
    args = parser.parse_args()
    if args.mode == "direct" and (args.posted_writes or args.native_oracle):
        parser.error("--posted-writes and --native-oracle require a native bridge mode")
    if args.posted_writes and args.native_oracle:
        parser.error("--native-oracle already models native write acceptance")
    if args.interleave and args.mode != "batch-window":
        parser.error("--interleave requires --mode batch-window")
    original = args.codec.resolve(strict=True)
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    build_input, options, flags, rtl, cases, oracle, input_hashes, frames, hevc = replay_input(
        original, out, args.fixture, args.frames)
    for path, expected in input_hashes.items():
        if digest(path) != expected:
            raise ValueError(f"incorrect fixture hash: {path}")
    tops = [REPLAY / "prores_lane_sim.sv"] if args.mode == "direct" else native_wrapper(
        out, args.mode, args.posted_writes, args.native_oracle, args.write_batch, args.read_window, args.interleave)
    driver = specialize_driver(out, frames, args.native_oracle)
    top_option = options.index("--top-module") + 1
    command = options[:top_option] + ["prores_lane_sim"]
    command[command.index("--Mdir") + 1] = str(out / "obj")
    command[command.index("-j") + 1] = str(args.jobs)
    if args.native_oracle == 256:
        # The real Bank A base is zero, so its unsigned lower range check is constant.
        command.append("-Wno-UNSIGNED")
    command.extend(flags)
    rtl.extend(tops)
    command.extend(map(str, rtl + [driver]))
    tool = Path(command[0])
    env = dict(os.environ)
    env.setdefault("VERILATOR_ROOT", str(tool.parents[1] / "share/verilator"))
    env.setdefault("VERILATOR_BIN", "../../bin/verilator_bin")
    with (out / "build.log").open("w", encoding="utf-8") as log:
        subprocess.run(command, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)

    capture = out / "capture.obu"
    run = [str(out / "obj/Vprores_lane_sim"), str(cases), str(oracle), str(capture)]
    output = out / "replay.log"
    with output.open("w", encoding="utf-8") as log:
        subprocess.run(run, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=2400)
    trace = output.read_text(encoding="utf-8")
    elapsed = list(map(int, re.findall(r"elapsed_codec_cycles=(\d+)", trace)))
    expected_frames = frames + (2 if frames == 6 else 0)
    if len(elapsed) != expected_frames or "CODEC_PERSONA_LANE: PASS" not in trace:
        raise RuntimeError("the codec oracle did not complete all expected frames")
    capture_digest = digest(capture)
    if hevc and capture_digest != hevc["capture_sha256"]:
        raise RuntimeError("the native bridge HEVC capture differs from the direct AXI receipt")
    result = {
        "codec": "hevc" if hevc else "prores",
        "mode": args.mode,
        "fixture": str(cases) if hevc else args.fixture or "held-out",
        "codec_mhz": 125,
        "memory_mhz": 200,
        "memory_model": ("300 ns read / 80 ns native write visibility, finite 24-command queues"
                         if args.native_oracle else "300 ns read / 80 ns AXI write response"),
        "native_transactor_posted_writes": args.posted_writes,
        "native_oracle_width_bits": args.native_oracle,
        "native_write_batch": args.write_batch if args.mode.startswith("batch") else 1,
        "native_read_window": args.read_window if args.mode.endswith("window") else 1,
        "native_interleaved_reads": args.interleave,
        "boundary": "One persona descriptor submission to fenced output result",
        "codec_cycles": elapsed,
        "frame_service_ms": [round(cycles * 0.000008, 6) for cycles in elapsed],
        "codec_source_receipt_sha256": digest(build_input),
        "input_sha256": {str(path): value for path, value in input_hashes.items()},
        "case_table_sha256": digest(cases),
        "capture_sha256": capture_digest,
        "rtl_sha256": {str(path): digest(path) for path in rtl},
        "oracle_driver_sha256": digest(driver),
        "command": command,
        "run": run,
    }
    (out / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(out / "result.json")


if __name__ == "__main__":
    main()
