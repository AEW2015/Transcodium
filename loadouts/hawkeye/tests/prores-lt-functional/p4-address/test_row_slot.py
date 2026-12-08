#!/usr/bin/env python3
"""Compare the exact C6 and one-hot row writers on the same clock and inputs."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
from runpy import run_path
import shutil
import subprocess

from stage import replace
from stage_c2h_ar import HERE, checked_deck, digest
from stage_row_slot import BENCH_SHA, BUFFER, BUFFER_SHA, C6_BASE, WRITER, candidate, checked_candidate


BENCH = HERE / "writer_ingress_tb.cpp"
MODULE = Path(WRITER).stem
DIRECTION = {
    "start_ready": "", "write_ready": "", "decode_done_ready": "", "quiesced": "",
    "awvalid": "", "wvalid": "", "bready": "", "done_valid": "", "surface_valid": "",
    "done_status": "[7:0]", "published_base": "[ADDR_BITS-1:0]", "awaddr": "[ADDR_BITS-1:0]",
    "wdata": "[255:0]", "wstrb": "[31:0]",
}

CHECKS = """    always @(posedge clk) if (!rst) begin
        if ({start_ready, write_ready, decode_done_ready, quiesced, awvalid, wvalid, bready, done_valid, surface_valid} !==
            {c6_start_ready, c6_write_ready, c6_decode_done_ready, c6_quiesced, c6_awvalid, c6_wvalid,
             c6_bready, c6_done_valid, c6_surface_valid})
            $fatal(1, "C6 and row slot handshakes differ");
        if ((awvalid && awaddr !== c6_awaddr) || (wvalid && {wdata, wstrb} !== {c6_wdata, c6_wstrb}))
            $fatal(1, "C6 and row slot AW or W payload differs");
        if (done_valid && {done_status, published_base} !== {c6_done_status, c6_published_base})
            $fatal(1, "C6 and row slot frame result differs");
        if ({dut.stage_valid, dut.stage_advance, dut.stage_record, dut.issue, dut.abort_frame} !==
            {ref_dut.stage_valid, ref_dut.stage_advance, ref_dut.stage_record, ref_dut.issue, ref_dut.abort_frame})
            $fatal(1, "C6 and row slot stage or immediate fault differs");
        if (ref_dut.stage_valid) begin
            if (dut.stage_slots !== (12'd1 << {ref_dut.rows[0].row_group, ref_dut.stage_line[1:0]}))
                $fatal(1, "one-hot select does not match the C6 line and group");
            if ({dut.stage_collision, dut.stage_blocked} !== {ref_dut.stage_collision, ref_dut.stage_blocked})
                $fatal(1, "C6 and row slot collision or blocked credit differs");
        end
    end
    for (genvar bank = 0; bank < 4; bank++) begin : checked_rows
        always @(posedge clk) if (!rst && ref_dut.stage_valid) begin
            if (dut.rows[bank].address !== ref_dut.rows[bank].address)
                $fatal(1, "C6 and row slot absolute line number differs");
        end
    end
endmodule
"""

FAULT_CASES = """    model.start();
    model.token(0, 0, 4);
    model.token(129, 0, 4);
    check(model.finish(0, 0xf1) == 0, "a different tag claimed the same live slot");

    model.start();
    for (unsigned col = 0; col < 32; ++col) model.token(32 + col, 0, 4);
    check(model.finish(0, 0xf1) == 0, "a complete line in the wrong row order was posted");

    model.start();
    for (unsigned col = 0; col < 32; ++col)
        for (unsigned slot = 0; slot < 3; ++slot) model.token(32 * slot + col, 0, 4);
    check(model.finish(0, 0xf3) == 12, "three interleaved row slots did not recover after the faults");
    std::cout << "P4_ROW_SLOT_PASS lines=97200 bytes=3110400 stalls=" << model.stalls
              << " cycles=" << model.checked_cycles() << " fault_cases=7 interleaved_lines=12\\n";
"""


def wrapper(control):
    header = control.decode().split("    localparam int UV_BASE", 1)[0]
    declarations = "".join(f"    logic {width} c6_{name};\n" for name, width in DIRECTION.items())
    connections = "".join(f"        .{name}(c6_{name}),\n" for name in DIRECTION)
    return (header + declarations + f"    {MODULE}_c6 #(.ADDR_BITS(ADDR_BITS)) ref_dut (\n" +
            connections + f"        .*\n    );\n    {MODULE}_row_slots #(.ADDR_BITS(ADDR_BITS)) dut (.*);\n" + CHECKS)


def run(control, output, simulator):
    _, sources = checked_deck(control, C6_BASE)
    original = sources[WRITER]
    transformed = candidate(original)
    buffer = sources[BUFFER]
    bench = BENCH.read_bytes()
    if digest(buffer) != BUFFER_SHA or digest(bench) != BENCH_SHA:
        raise ValueError("expected the exact C6 ingress buffer and whole-frame driver")

    output.mkdir(parents=True)
    rtl = wrapper(original)
    cpp = replace(bench.decode(), "    unsigned stalls = 0;",
                  "    unsigned stalls = 0;\n    unsigned checked_cycles() const { return cycles; }")
    cpp = replace(cpp, '    std::cout << "P4_WRITER_INGRESS_PASS lines=97200 bytes=3110400 stalls=" << model.stalls\n'
                  '              << " independent_aw_w=1 quiesce=1 fault_cases=5 recovery=1\\n";\n', FAULT_CASES)
    files = {
        f"{MODULE}.sv": rtl.encode(),
        f"{MODULE}_c6.sv": replace(original.decode(), f"module {MODULE} #(", f"module {MODULE}_c6 #(").encode(),
        f"{MODULE}_row_slots.sv": replace(transformed.decode(), f"module {MODULE} #(", f"module {MODULE}_row_slots #(").encode(),
        Path(BUFFER).name: buffer,
        "row_slot_tb.cpp": cpp.encode(),
    }
    for name, data in files.items():
        (output / name).write_bytes(data)
    environment = run_path(str(HERE.parents[1] / "hevc-native-replay/replay.py"))["verilator_environment"](simulator)
    obj = output / "obj"
    with (output / "build.log").open("w") as log:
        subprocess.run([simulator, "--cc", "--exe", "--build", "--assert", "-j", "1", "--top-module", MODULE,
                        "--Mdir", obj, *(output / name for name in files)],
                       env=environment, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=300)
    run_log = output / "run.log"
    with run_log.open("w") as log:
        subprocess.run([obj / f"V{MODULE}"], stdout=log, stderr=subprocess.STDOUT, check=True, timeout=90)
    matches = re.findall(r"^P4_ROW_SLOT_PASS lines=97200 bytes=3110400 stalls=(\d+) cycles=(\d+) "
                         r"fault_cases=7 interleaved_lines=12$", run_log.read_text(), re.M)
    if len(matches) != 1:
        raise ValueError(f"the exact row slot regression did not finish: {run_log}")
    stalls, cycles = map(int, matches[0])
    result = {"schema": 1, "scope": "P4 C6 and one-hot scaler row writer cycle comparison",
              "base_id": C6_BASE, "physical_hardware": False, "cycle_match": True,
              "control_sha256": digest(original), "buffer_sha256": digest(buffer),
              "candidate_sha256": digest(transformed), "original_bench_sha256": digest(bench),
              "regression_sha256": digest(Path(__file__).read_bytes()),
              "comparison_rtl_sha256": digest(files[f"{MODULE}.sv"]), "driver_sha256": digest(files["row_slot_tb.cpp"]),
              "frame_lines": 97200, "frame_bytes": 3110400, "checked_cycles": cycles, "input_stall_cycles": stalls,
              "fault_cases": 7, "interleaved_lines": 12}
    receipt = output / "result.json"
    receipt.write_text(json.dumps(result, indent=2) + "\n")
    checked_candidate(original, receipt)
    return receipt


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("control", type=Path, help="exact C6 model-project directory")
    cli.add_argument("output", type=Path, help="fresh directed replay directory")
    cli.add_argument("--verilator", default="verilator")
    args = cli.parse_args()
    tool = Path(shutil.which(args.verilator) or args.verilator).resolve(strict=True)
    print(run(args.control.resolve(), args.output.resolve(), tool))
