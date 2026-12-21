#!/usr/bin/env python3
"""Run one occupied ProRes lane from the shared two-slot bench through native EMIF."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from prepare_codec_emif import AXI_PORTS, instance
from pr_manifest import digest


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
SHARED = HERE.parent / "codec" / "shared"
PROFILES = {"serial-40": (40, True), "paired-40": (40, False), "paired-unpaced": (None, False)}
sys.path.insert(0, str(SHARED))
from stage_sources import stage
from replay import fixtures, check_decode


def replace(source, before, after):
    if source.count(before) != 1:
        raise ValueError(f"the shared bench source anchor changed: {before!r}")
    return source.replace(before, after, 1)


def shared_wrapper(path, native, interleave=False):
    source = (SHARED / "prores_shared_sim.sv").read_text(encoding="utf-8")
    source = replace(source, "    output logic encoder_busy", "    output logic [1:0] decode_started, decode_slot,\n"
                     "    output logic encoder_busy")
    source = replace(source, "        frame_command_t command;", '''`ifdef HAWKEYE_ASYMMETRIC_DECODE
        if (stream == 1) begin : four_worker_taps
            assign decode_started[stream] = lane.width_four.lane.stage.decode_started;
            assign decode_slot[stream] = lane.width_four.lane.stage.decode_slot;
        end else begin : two_worker_taps
            assign decode_started[stream] = lane.width_two.lane.stage.decode_started;
            assign decode_slot[stream] = lane.width_two.lane.stage.decode_slot;
        end
`else
        assign decode_started[stream] = lane.stage.decode_started;
        assign decode_slot[stream] = lane.stage.decode_slot;
`endif
        frame_command_t command;''')
    if native:
        start = source.index("    output logic [1:0] awvalid,")
        stop = source.index("    output logic [1:0] read_started,", start)
        source = source[:start] + '''    output logic [1:0] amm_read, amm_write,
    input logic [1:0] amm_ready, amm_readdatavalid,
    output logic [25:0] amm_address [2],
    output logic [6:0] amm_burstcount [2],
    output logic [511:0] amm_writedata [2],
    output logic [63:0] amm_byteenable [2],
    input logic [511:0] amm_readdata [2],
''' + source[stop:]
        wires = "".join(f"        {decl.split(' ', 1)[1]} {name};\n" for name, decl in AXI_PORTS.items())
        ordinary_ports = {name: name for name in AXI_PORTS}
        ordinary_ports.update({"clk": "memory_clk", "reset_n": "!reset", "calibrated": "1'b1", "idle": ""})
        for field in ("read", "write", "ready", "readdatavalid", "burstcount"):
            pin = f"amm_{field}"
            ordinary_ports[pin] = f"{pin}[stream]"
        for field in ("address", "writedata", "byteenable", "readdata"):
            pin = f"amm_{field}"
            ordinary_ports[pin] = f"{pin}[stream]"
        a_ports = dict(ordinary_ports)
        a_ports.update({"amm_address": "amm_address[stream][24:0]", "amm_writedata": "amm_writedata[stream][255:0]",
                        "amm_byteenable": "amm_byteenable[stream][31:0]", "amm_readdata": "amm_readdata[stream][255:0]"})
        policy = f".BANK_BASE(DDR_BASE), .READ_WINDOW(16), .INTERLEAVE_READS(1'b{int(interleave)})"
        a_bridge = instance("hawkeye_emif_batch", "bridge", a_ports,
                            f" #(.MEM_WIDTH(256), .MEM_ADDR_WIDTH(25), {policy})")
        b_bridge = instance("hawkeye_emif_batch", "bridge", ordinary_ports,
                            f" #(.MEM_WIDTH(512), .MEM_ADDR_WIDTH(26), {policy})")
        memory = '''        if (stream == 0) begin : bank_a
            assign amm_address[stream][25] = 0;
            assign amm_writedata[stream][511:256] = 0;
            assign amm_byteenable[stream][63:32] = 0;
''' + a_bridge + "        end else begin : bank_b\n" + b_bridge + "        end\n"
        source = replace(source, "        frame_command_t command;", wires + memory + "        frame_command_t command;")
        for port in AXI_PORTS:
            source = replace(source, f".{port}({port}[stream])", f".{port}")
    path.write_text(source, encoding="utf-8")


def specialize_driver(path):
    source = (SHARED / "prores_shared_tb.cpp").read_text(encoding="utf-8")
    source = replace(source, "    bool overlapped = false;", "    bool overlapped = false;\n    bool serialize = false;")
    source = replace(source, "    std::uint64_t read_beats = 0, write_beats = 0;\n    unsigned sequence",
                     "    std::uint64_t read_beats = 0, write_beats = 0, decode = 0;\n    unsigned sequence")
    source = replace(source, "        overlapped |= lanes[0].submitted > lanes[0].next && lanes[1].submitted > lanes[1].next;",
                     "        overlapped |= lanes[0].submitted > lanes[0].next + 1;")
    source = replace(source, "             std::string_view mode, unsigned period, bool staggered) {",
                     "             std::string_view mode, unsigned period, bool staggered, bool serial) {\n"
                     "        serialize = serial;")
    source = replace(source, "                if (lane.submitted == frames[i].size()) continue;",
                     "                if (lane.submitted == frames[i].size()) continue;\n"
                     "                if (serialize && (lane.work[0].live || lane.work[1].live)) continue;")
    start = source.index("        const bool lookahead_covered")
    stop = source.index('        std::cout << "overlap', start)
    source = source[:start] + '''        require(!fault_returned && !context_reset_seen && !dut.encoder_busy &&
                stale_release_probes == frames[0].size() && (!serialize || !overlapping_admissions) &&
                (serialize || period || (overlapped && overlapping_admissions)), "single-stream ownership test failed");
''' + source[stop:]
    source = replace(source, '                                  << job.write_beats << std::endl;',
                     "                                  << job.write_beats << '\\t' << job.decode << std::endl;")
    source = replace(source, '    require(argc == 11,', '    require(argc == 12,')
    start = source.index("    const std::array pictures =")
    stop = source.index("    std::array out", start)
    source = source[:start] + '''    const std::array pictures = {read_cases(argv[1], argv[2]), std::vector<Picture>{}};
''' + source[stop:]
    source = replace(source, 'pictures, out, mode, std::stoul(argv[8]), std::string_view(argv[9]) == "staggered");',
                     'pictures, out, mode, std::stoul(argv[8]), false, std::string_view(argv[11]) == "serial");')
    source = replace(source, "        dut.clk = 1;", '''        for (unsigned stream = 0; stream < lanes.size(); ++stream) {
            if (bit(dut.decode_started, stream)) {
                auto& job = lanes[stream].work[bit(dut.decode_slot, stream)];
                require(job.live && !job.decode, "decode did not correspond to one live slot");
                job.decode = codec_ticks;
            }
        }
        dut.clk = 1;''')
    path.write_text(source, encoding="utf-8")


def measure(binary, out, lane_fixture, recon, ffmpeg, rate, serial, rounds):
    table, oracle = lane_fixture
    capture = out / "capture.obu"
    mode = "serial" if serial else "paired"
    period = round(125_000_000 / rate) if rate else 0
    command = [binary, table, oracle, capture, table, oracle, out / "unused.obu", "normal", str(period),
               "simultaneous", "8000", mode]
    trace = out / "trace.tsv"
    with trace.open("wb") as log:
        subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=1800)
    if digest(capture) != digest(oracle):
        raise ValueError("the single-lane capture differs from its reference")
    rows = [line.split("\t") for line in trace.read_text().splitlines()]
    keys = ("stream", "sequence", "arrival", "admission", "reader", "encoder", "publication", "completion",
            "bytes", "read_beats", "write_beats", "decode")
    frames = [dict(zip(keys, map(int, row[1:]), strict=True)) for row in rows if row[0] == "frame"]
    count = rounds * 6
    if [(f["stream"], f["sequence"]) for f in frames] != [(0, n) for n in range(count)]:
        raise ValueError("the flight lost, reordered or duplicated a picture")
    milestones = {(row[0], int(row[2])): int(row[3]) for row in rows
                  if row[0] in ("last_pixel", "last_byte") and row[1] == "0"}
    def ms(cycles):
        return round(cycles * 0.000008, 6)
    for f, previous in zip(frames, [None, *frames[:-1]], strict=True):
        if not f["arrival"] <= f["admission"] <= f["decode"] <= f["reader"] <= f["publication"] <= f["completion"]:
            raise ValueError(f"invalid decode-to-publication trace for picture {f['sequence']}")
        f["arrival_to_completion_ms"] = ms(f["completion"] - f["arrival"])
        f["admission_to_completion_ms"] = ms(f["completion"] - f["admission"])
        f["admission_to_decode_ms"] = ms(f["decode"] - f["admission"])
        f["decode_scale_to_hd_reader_ms"] = ms(f["reader"] - f["decode"])
        f["hd_reader_to_encoder_grant_ms"] = ms(f["encoder"] - f["reader"])
        f["encoder_grant_to_fence_ms"] = ms(f["publication"] - f["encoder"])
        f["admission_gap_ms"] = ms(f["admission"] - previous["admission"]) if previous else None
        f["completion_gap_ms"] = ms(f["completion"] - previous["completion"]) if previous else None
        if rate:
            f["backlog_at_arrival"] = sum(p["arrival"] <= f["arrival"] < p["completion"] for p in frames)
        if milestones:
            last_pixel = milestones["last_pixel", f["sequence"]]
            last_byte = milestones["last_byte", f["sequence"]]
            if not f["encoder"] <= last_pixel <= last_byte <= f["publication"]:
                raise ValueError(f"invalid encoder-to-fence trace for picture {f['sequence']}")
            f["encoder_grant_to_last_pixel_ms"] = ms(last_pixel - f["encoder"])
            f["last_pixel_to_last_av1_byte_ms"] = ms(last_byte - last_pixel)
            f["last_av1_byte_to_fence_ms"] = ms(f["publication"] - last_byte)
    result = {"command": list(map(str, command)), "admission_limit": 1 if serial else 2, "rate": rate,
              "picture_count": count, "simulated_hold_after_completion_ms": 1.6,
              "frames": frames, "slot_checks": [row for row in rows if row[0] == "overlap"],
              "capture_sha256": digest(capture), "source_sha256": digest(table),
              "worst_completion_gap_ms": max(f["completion_gap_ms"] for f in frames[1:]),
              "worst_arrival_to_completion_ms": max(f["arrival_to_completion_ms"] for f in frames),
              "worst_admission_to_completion_ms": max(f["admission_to_completion_ms"] for f in frames),
              "inter_completion_pictures_per_second": round((count - 1) * 125_000_000 /
                  (frames[-1]["completion"] - frames[0]["completion"]), 6),
              "peak_backlog": max(f["backlog_at_arrival"] for f in frames) if rate else None,
              "late_at_50ms": sum(f["arrival_to_completion_ms"] > 50 for f in frames) if rate else None,
              "decoders_sha256": check_decode(ffmpeg, capture, recon, out / "decode")}
    (out / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path, nargs="?")
    parser.add_argument("--base", type=Path, default=ROOT / "build/hawkeye-integration/four-workers")
    parser.add_argument("--donor", type=Path, default=ROOT.parent / "agilex5-hevc-av1")
    parser.add_argument("--context", type=Path, default=ROOT / "build/hawkeye-codec/av1-banked-4")
    parser.add_argument("--ffmpeg", type=Path, default=ROOT.parent / "pcie_dp_ddr_overlay_a5_es/capture/tools/ffmpeg")
    parser.add_argument("--detail", type=Path)
    parser.add_argument("--fixture", choices=("original", "held-out"), default="held-out")
    parser.add_argument("--mode", choices=("direct", "native"), default="native")
    parser.add_argument("--rounds", type=int, choices=range(1, 21), default=1)
    parser.add_argument("--reuse-model", type=Path)
    parser.add_argument("--profile", action="append", choices=PROFILES)
    parser.add_argument("--interleave", action="store_true", help="allow ordinary reads during native write verification")
    parser.add_argument("--emit-native-wrapper", type=Path)
    args = parser.parse_args()
    if args.interleave and args.mode != "native":
        parser.error("--interleave requires the native model")
    if args.emit_native_wrapper:
        shared_wrapper(args.emit_native_wrapper, True, args.interleave)
        return
    if not args.out:
        parser.error("output directory is required")
    out = args.out.resolve()
    native = args.mode == "native"
    if args.reuse_model:
        previous = args.reuse_model.resolve(strict=True)
        receipt_path = previous / "build-inputs.json"
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        if receipt["mode"] != args.mode or receipt.get("interleave", False) != args.interleave or any(digest(Path(path)) != expected
                                              for path, expected in receipt["sources_sha256"].items()):
            raise ValueError("the reused model has different inputs or memory mode")
        out.mkdir(parents=True)
        (out / receipt_path.name).write_bytes(receipt_path.read_bytes())
        binary = previous / "obj/Vprores_shared_sim"
    else:
        binary = build_model(out, args.base, native, args.interleave)
    detail = args.detail.resolve(strict=True) if args.detail else None
    cases, recon = fixtures(args.donor.resolve(strict=True), args.context.resolve(strict=True), "normal",
                            args.ffmpeg.resolve(strict=True), out, detail)
    chosen = 1 if args.detail or args.fixture == "held-out" else 0
    table, oracle = cases[chosen]
    if args.rounds > 1:
        repeated_table, repeated_oracle = out / "repeated-cases.txt", out / "repeated-expected.obu"
        repeated_table.write_text((table.read_text(encoding="utf-8").rstrip() + "\n") * args.rounds, encoding="utf-8")
        repeated_oracle.write_bytes(oracle.read_bytes() * args.rounds)
        table, oracle = repeated_table, repeated_oracle
    profiles = dict.fromkeys(args.profile or PROFILES)
    with ThreadPoolExecutor(max_workers=len(profiles)) as pool:
        runs = {}
        for admission in profiles:
            rate, serial = PROFILES[admission]
            run = out / admission
            run.mkdir()
            runs[run] = pool.submit(measure, binary, run, (table, oracle), recon[chosen] * args.rounds,
                                    args.ffmpeg, rate, serial, args.rounds)
        for run, result in runs.items():
            result.result()
            print(run / "result.json", flush=True)


def build_model(out, base, native, interleave):
    pinned, donor_inputs = stage(base.resolve(strict=True), out, ROOT)
    top, driver = out / "prores_shared_sim.sv", out / "prores_shared_tb.cpp"
    shared_wrapper(top, native, interleave)
    specialize_driver(driver)
    authored = [ROOT / "transcoder/hawkeye_frame_pkg.sv", ROOT / "transcoder/codec_lane_control.sv",
                SHARED / "av1_encoder_link.sv", SHARED / "av1_shared_encoder.sv", SHARED / "prores_two_slot_lane.sv"]
    options = pinned["command"]
    command = options[:options.index("--top-module") + 1] + ["prores_shared_sim"]
    command[command.index("--Mdir") + 1] = str(out / "obj")
    command += ["-DHAWKEYE_TWO_SLOTS", "-CFLAGS", "-DHAWKEYE_TWO_SLOTS"]
    header = None
    if native:
        authored.extend(HERE / name for name in ("hawkeye_emif_bridge.sv", "hawkeye_emif_batch.sv", "hawkeye_emif_read_window.sv"))
        header = out / "native_memory_edge.inc"
        header.write_bytes((SHARED / header.name).read_bytes())
        command += ["-CFLAGS", "-DHAWKEYE_NATIVE_EMIF"]
    if interleave:
        authored.append(HERE / "hawkeye_emif_command_mux.sv")
    snapshot = out / "authored"
    snapshot.mkdir()
    inputs = [Path(shutil.copy2(path, snapshot / path.name)) for path in authored] + [top, driver, *donor_inputs]
    command += list(map(str, inputs))
    tool = Path(command[0])
    env = dict(os.environ)
    env.setdefault("VERILATOR_ROOT", str(tool.parents[1] / "share/verilator"))
    env.setdefault("VERILATOR_BIN", "../../bin/verilator_bin")
    recorded = inputs + ([header] if header else [])
    receipt = {"command": command, "mode": "native" if native else "direct", "interleave": interleave,
               "codec_mhz": 125, "memory_mhz": 200,
               "sources_sha256": {str(path): digest(path) for path in recorded}}
    (out / "build-inputs.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    with (out / "build.log").open("wb") as log:
        subprocess.run(command, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)
    return out / "obj/Vprores_shared_sim"


if __name__ == "__main__":
    main()
