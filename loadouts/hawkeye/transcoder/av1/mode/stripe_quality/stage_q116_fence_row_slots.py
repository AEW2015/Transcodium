#!/usr/bin/env python3
"""Predecode the a43436 writer row slots without delaying fault or fence visibility."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
from runpy import run_path
import subprocess

from replay_wide_av1_transport import HAWKEYE, digest, replace
from stage_p1_wide_av1 import paired_sources, sha


CONTROL = "a43436fe93f7a2495dd28f3c653ceb51fb749eb6b28c62fd24ec472b8e86da93"
WRITER = "codec-rtl/prores_half_nv12_bank2b.sv"
WRITER_SHA = "6ac7959bbab3e23384a1b565a8120a1e6f1584dc9de34dfe11d13d3c77f5c4aa"
FENCES = "codec-rtl/p1-stripe/prores_nv12_stripe_fences.sv"
FENCE_SHA = "6d7db66ba17c25c7c40d336aebd312f23f3dbe8cd0c75603b21cc1f0b306db8d"
MODULE = "prores_half_nv12_bank2b"
DRIVER = HAWKEYE / "tests/prores-lt-functional/p4-address/writer_ingress_tb.cpp"
DRIVER_SHA = "7046ebac86340fea9b5bc3302283e8eac084530caf26d582ede2ce98b81933a5"


def sources(project):
    original = (project / WRITER).read_bytes()
    if sha(original) != WRITER_SHA or digest(project / FENCES) != FENCE_SHA:
        raise ValueError("the a43436 NV12 writer or stripe fences differ from the routed control")
    text = replace(original.decode(), """    logic [2:0] stage_row;
    logic [4:0] stage_lane;
    logic [LINE_BITS-1:0] stage_line;
    logic [31:0] stage_data;
    logic [31:0] lane_mask;""", """    logic [4:0] stage_lane;
    logic [11:0] stage_slots;
    logic [1:0] selected_group, stage_group;
    logic [31:0] lane_mask;

    // Two luma groups and one UV group each have four line slots.
    assign selected_group = selected_column.uv ? 2'd2 : {1'b0, selected_column.row[2]};""")
    text = replace(text, """                stage_row <= selected_column.row;
                stage_uv <= selected_column.uv;
                stage_lane <= selected_column.lane;
                stage_line <= selected_column.line;
                stage_data <= selected_column.data;""", """                stage_uv <= selected_column.uv;
                stage_lane <= selected_column.lane;
                stage_group <= selected_group;
                stage_slots <= 12'd1 << {selected_group, selected_column.line[1:0]};""")
    text = replace(text, """        logic [31:0] mask [16];
        logic [LINE_BITS-1:0] tag [16];
        logic [255:0] data [16];""", """        logic [31:0] mask [12];
        logic [LINE_BITS-1:0] tag [12];
        logic [255:0] data [12];""")
    text = replace(text, """        logic [1:0] sample;
        logic [1:0] row_group;
        logic [3:0] slot;
        logic [LINE_BITS-1:0] address;
        logic enabled, full;
        logic [31:0] next_mask;
        logic [255:0] merged;
        assign sample = 2'(bank) - stage_row[1:0];
        assign enabled = !stage_uv || sample < 2;
        assign row_group = stage_uv ? 2'd2 : {1'b0,stage_row[2]};
        assign slot = {row_group,stage_line[1:0]};
        assign address = stage_line + LINE_BITS'(60)*LINE_BITS'(sample);
        assign next_mask = mask[slot] | lane_mask;
        assign full = &next_mask;
        assign stage_collision[bank] = enabled &&
                 ((mask[slot] != 0 && tag[slot] != address) || |(mask[slot] & lane_mask) ||
                  (full && expected_line[row_group] != address));
        assign stage_blocked[bank] = enabled && full && completed_valid[bank];
        always_comb begin
            merged = data[slot];
            merged[stage_lane*8+:8] = stage_data[sample*8+:8];
        end""", """        logic [1:0] selected_sample;
        logic [LINE_BITS-1:0] address;
        logic [7:0] sample_byte;
        logic enabled, full;
        logic [31:0] active_mask, next_mask;
        logic [11:0] collisions;
        logic [255:0] merged;
        assign selected_sample = 2'(bank) - selected_column.row[1:0];

        // Carry the per-bank descriptor alongside the accepted column.
        always_ff @(posedge clk) begin
            if (transfer_column) begin
                enabled <= !selected_column.uv || selected_sample < 2;
                address <= selected_column.line + LINE_BITS'(60)*LINE_BITS'(selected_sample);
                sample_byte <= selected_column.data[selected_sample*8+:8];
            end
        end

        assign next_mask = active_mask | lane_mask;
        assign full = &next_mask;
        assign stage_collision[bank] = enabled &&
                 ((|collisions) || (full && expected_line[stage_group] != address));
        assign stage_blocked[bank] = enabled && full && completed_valid[bank];
        always_comb begin
            active_mask = '0;
            merged = '0;
            for (int slot = 0; slot < 12; slot++) begin
                active_mask |= mask[slot] & {32{stage_slots[slot]}};
                merged |= data[slot] & {256{stage_slots[slot]}};
                // Resolve collisions at each row slot before selecting its result.
                collisions[slot] = stage_slots[slot] &&
                                   ((mask[slot] != 0 && tag[slot] != address) || |(mask[slot] & lane_mask));
            end
            merged[stage_lane*8+:8] = sample_byte;
        end""")
    text = replace(text, "for (int i=0; i<16; i++) mask[i] <= 0;", "for (int i=0; i<12; i++) mask[i] <= 0;")
    text = replace(text, """                    mask[slot] <= full ? 32'd0 : next_mask;
                    tag[slot] <= address;
                    data[slot][stage_lane*8+:8] <= stage_data[sample*8+:8];""", """                    for (int slot = 0; slot < 12; slot++) begin
                        if (stage_slots[slot]) begin
                            mask[slot] <= full ? 32'd0 : next_mask;
                            tag[slot] <= address;
                            data[slot][stage_lane*8+:8] <= sample_byte;
                        end
                    end""")
    text = text.replace("[row_group]", "[stage_group]")
    return {WRITER: text.encode()}


def wrapper(original):
    header = original.decode().split("    localparam int UV_BASE", 1)[0]
    results = {"start_ready": "", "write_ready": "", "decode_done_ready": "", "quiesced": "",
               "awvalid": "", "wvalid": "", "bready": "", "done_valid": "", "surface_valid": "",
               "done_status": "[7:0]", "published_base": "[ADDR_BITS-1:0]", "awaddr": "[ADDR_BITS-1:0]",
               "wdata": "[255:0]", "wstrb": "[31:0]", "stripes_fenced": "[16:0]"}
    declarations = "".join(f"    logic {width} control_{name};\n" for name, width in results.items())
    connections = "".join(f"        .{name}(control_{name}),\n" for name in results)
    return header + declarations + f"""    {MODULE}_control #(.ADDR_BITS(ADDR_BITS)) reference (
{connections}        .*
    );
    {MODULE}_local_slots #(.ADDR_BITS(ADDR_BITS)) dut (.*);

    always @(posedge clk) if (!rst) begin
        if ({{start_ready, write_ready, decode_done_ready, quiesced, awvalid, wvalid, bready, done_valid,
              surface_valid, stripes_fenced}} !==
            {{control_start_ready, control_write_ready, control_decode_done_ready, control_quiesced,
              control_awvalid, control_wvalid, control_bready, control_done_valid, control_surface_valid,
              control_stripes_fenced}})
            $fatal(1, "writer handshakes or fence visibility changed");
        if ((awvalid && awaddr !== control_awaddr) || (wvalid && {{wdata, wstrb}} !== {{control_wdata, control_wstrb}}))
            $fatal(1, "writer address or data changed");
        if (done_valid && {{done_status, published_base}} !== {{control_done_status, control_published_base}})
            $fatal(1, "published frame result changed");
        if ({{dut.stage_valid, dut.stage_advance, dut.stage_record, dut.issue, dut.abort_frame}} !==
            {{reference.stage_valid, reference.stage_advance, reference.stage_record, reference.issue, reference.abort_frame}})
            $fatal(1, "writer issue or same-cycle abort changed");
        if (reference.stage_valid) begin
            if (dut.stage_slots !== (12'd1 << {{reference.rows[0].row_group, reference.stage_line[1:0]}}))
                $fatal(1, "predecoded slot does not match the original writer");
            if ({{dut.stage_collision, dut.stage_blocked}} !== {{reference.stage_collision, reference.stage_blocked}})
                $fatal(1, "collision or backpressure changed");
        end
    end
    for (genvar bank = 0; bank < 4; bank++) begin : addresses
        always @(posedge clk) if (!rst && reference.stage_valid)
            if (dut.rows[bank].address !== reference.rows[bank].address)
                $fatal(1, "predecoded bank address changed");
    end
endmodule
"""


def checked_driver():
    source = DRIVER.read_bytes()
    if sha(source) != DRIVER_SHA:
        raise ValueError("the checked Bank A writer stimulus changed")
    text = replace(source.decode(), "struct Reply { unsigned due; bool error; };", "struct Reply { unsigned due, line; bool error; };")
    text = replace(text, "    bool error_reply = false;", """    unsigned fail_write = FrameBytes / 32;
    unsigned fence_mask = 0;
    bool saw_b_error = false;
    std::array<unsigned,17> stripe_retired{};""")
    text = replace(text, "        const Accepted accepted", """        const bool error_now = dut.bvalid && dut.bready && dut.bresp;
        check(dut.stripes_fenced == (saw_b_error || error_now ? 0 : fence_mask),
              "stripe fence visibility differs from the successful responses");
        if (error_now) {
            if (fence_mask) revoked_fences = __builtin_popcount(fence_mask);
            saw_b_error = true;
        }
        const Accepted accepted""")
    text = replace(text, "        if (dut.bvalid && dut.bready) replies.pop_front();", """        if (dut.bvalid && dut.bready) {
            const unsigned line = replies.front().line;
            const unsigned stripe = line < Luma / 32 ? line / (64 * 60) : (line - Luma / 32) / (32 * 60);
            if (!error_now && ++stripe_retired[stripe] == (stripe == 16 ? 5040 : 5760)) fence_mask |= 1u << stripe;
            replies.pop_front();
        }""")
    text = replace(text, "replies.push_back({cycles + 6 + cycles % 15, error_reply && writes == 0});",
                   "replies.push_back({cycles + 6 + cycles % 15, offset / 32, writes == fail_write});")
    text = replace(text, "++cycles < 3'000'000", "++cycles < 6'000'000")
    text = replace(text, "    unsigned stalls = 0;", """    unsigned stalls = 0, revoked_fences = 0;
    unsigned checked_cycles() const { return cycles; }
    unsigned visible_fences() const { return __builtin_popcount(fence_mask); }""")
    text = replace(text, "    void start(bool bad_response = false) {", "    void start(bool bad_response = false, bool final_error = false) {")
    text = replace(text, "        error_reply = bad_response;", """        fail_write = final_error ? FrameBytes / 32 - 1 : bad_response ? 0 : FrameBytes / 32;
        stripe_retired.fill(0);
        fence_mask = 0;
        saw_b_error = false;""")
    text = replace(text, "    model.start();\n    for (unsigned row = 0; row < 1080; row += 4)",
                   "    for (bool final_error : {false, true}) {\n    model.start(false, final_error);\n    for (unsigned row = 0; row < 1080; row += 4)")
    text = replace(text, "    check(model.finish(0, 0, true) == FrameBytes / 32, \"missing NV12 lines\");", """    check(model.finish(0, final_error ? 0xf2 : 0, true) == FrameBytes / 32, "missing NV12 lines");
    check(model.visible_fences() == (final_error ? 16 : 17), "wrong number of acknowledged stripe fences");
    }
    check(model.revoked_fences == 16, "late B error did not revoke already visible stripe fences");""")
    return replace(text, """    std::cout << "P4_WRITER_INGRESS_PASS lines=97200 bytes=3110400 stalls=" << model.stalls
              << " independent_aw_w=1 quiesce=1 fault_cases=5 recovery=1\\n";""", """    model.start();
    model.token(0, 0, 4);
    model.token(129, 0, 4);
    check(model.finish(0, 0xf1) == 0, "a different live tag claimed the same slot");

    model.start();
    for (unsigned col = 0; col < 32; ++col) model.token(32 + col, 0, 4);
    check(model.finish(0, 0xf1) == 0, "an out-of-order complete row was posted");

    model.start();
    for (unsigned col = 0; col < 32; ++col)
        for (unsigned slot = 0; slot < 3; ++slot) model.token(32 * slot + col, 0, 4);
    check(model.finish(0, 0xf3) == 12, "interleaved live slots did not recover");
    std::cout << "Q116_FENCE_ROW_SLOTS_PASS frames=2 lines=194400 bytes=6220800 stalls=" << model.stalls
              << " cycles=" << model.checked_cycles() << " late_revoked=" << model.revoked_fences << " fault_cases=8\\n";""")


def main():
    cli = ArgumentParser(description=__doc__)
    for name in ("paired", "output"):
        cli.add_argument(name, type=lambda value: Path(value).resolve())
    cli.add_argument("--verilator", default="verilator")
    args = cli.parse_args()
    base, preps, _ = paired_sources(args.paired)
    model, fit = args.paired / "model-project", args.paired / "fit-project"
    candidate = sources(model)
    if (base != CONTROL or candidate != sources(fit) or
            any(prep["direct_files"].get(WRITER) != WRITER_SHA for prep in preps.values())):
        raise ValueError("expected the exact a43436 fit and model writer")
    output = args.output
    output.mkdir(mode=0o700)
    staged = output / WRITER
    staged.parent.mkdir(parents=True)
    staged.write_bytes(candidate[WRITER])
    original = (model / WRITER).read_bytes()
    files = {f"{MODULE}.sv": wrapper(original),
             f"{MODULE}_control.sv": replace(original.decode(), f"module {MODULE} #(", f"module {MODULE}_control #("),
             f"{MODULE}_local_slots.sv": replace(candidate[WRITER].decode(), f"module {MODULE} #(", f"module {MODULE}_local_slots #("),
             "writer_fence_tb.cpp": checked_driver(),
             "fences.vlt": '`verilator_config\n'
                           'lint_off -rule WIDTHEXPAND -file "*/prores_nv12_stripe_fences.sv" -lines 22\n'
                           'lint_off -rule UNSIGNED -file "*/prores_nv12_stripe_fences.sv" -lines 59\n'}
    for name, data in files.items():
        (output / name).write_text(data)
    tools = run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))
    verilator = tools["resolve_tool"](args.verilator)
    objects = output / "obj"
    with (output / "build.log").open("xb") as log:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--assert", "-j", "1", "--top-module", MODULE,
                        "--Mdir", objects, *(output / name for name in files), model / FENCES],
                       env=tools["verilator_environment"](verilator), stdout=log, stderr=subprocess.STDOUT,
                       check=True, timeout=180)
    with (output / "run.log").open("x") as log:
        subprocess.run([objects / f"V{MODULE}"], stdout=log, stderr=subprocess.STDOUT, check=True, timeout=120)
    rows = re.findall(r"^Q116_FENCE_ROW_SLOTS_PASS frames=2 lines=194400 bytes=6220800 stalls=(\d+) cycles=(\d+) late_revoked=16 fault_cases=8$",
                      (output / "run.log").read_text(), re.M)
    if len(rows) != 1 or int(rows[0][0]) <= 0:
        raise ValueError("incomplete writer cycle, stall, fence or fault coverage")
    stalls, cycles = map(int, rows[0])
    report = {"scope": "Cycle-exact q116 local-row writer and fence miter", "physical_hardware": False, "routed_timing": False,
              "base_id": base, "old_writer_sha256": WRITER_SHA, "candidate_sources_sha256": {WRITER: sha(candidate[WRITER])},
              "fences_sha256": FENCE_SHA, "model_preparation_sha256": digest(model / "preparation.json"),
              "testbench_sha256": {name: sha(data.encode()) for name, data in files.items()},
              "checked_cycles": cycles, "input_stall_cycles": stalls, "additional_writer_cycles": 0,
              "full_frames_checked": 2, "surface_bytes_checked": 6_220_800, "axi_lines_checked": 194_400,
              "successful_frame_stripes_fenced": 17, "previously_visible_fences_revoked_same_cycle": 16, "fault_cases": 8}
    (output / "result.json").write_text(json.dumps(report, indent=2) + "\n")
    print((output / "run.log").read_text().strip())


if __name__ == "__main__":
    main()
