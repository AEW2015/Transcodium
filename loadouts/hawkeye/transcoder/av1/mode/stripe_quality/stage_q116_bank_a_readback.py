#!/usr/bin/env python3
"""Stage and compare the two measured e049 Bank A readback boundaries."""

from argparse import ArgumentParser
from hashlib import file_digest
import json
from pathlib import Path
import re
from runpy import run_path
import shutil

from stage_p1_wide_av1 import HAWKEYE, HERE, replace, sha
from stage_q116_bank_a_native_release import BASE, BATCH, BRIDGE, MUX, PINS, READ_WINDOW, exact_sources, routed_path, simulate


NAMED = "signoff/p1/bound-audit.json"
NAMED_SHA = "ae16e414515bc86cbf8486be6886fcd1fb8e92498c4f114ef8dfc010d1a797e9"
PATHS = {
    "bank-a-readback-operands": ("ddr|a_bridge|verify_head[0]", "ddr|a_bridge|verify_expected[17]", "-0.203"),
    "bank-a-readback-compare": ("ddr|a_bridge|verify_expected[137]", "ddr|a_bridge|mismatch_groups[2]", "-0.112"),
}
BENCH = HAWKEYE / "transcoder/shell/hawkeye_emif_batch_tb.sv"
BENCH_SHA = "17376941ac3169ffcfda9ca6ee5ee3a1cf23614a11a2c2805fa3b9a85af23d82"
RECEIPT = HERE / "p1-q116-bank-a-readback-directed.json"


def evidence(root):
    routed_path(root)
    raw = (root / NAMED).read_bytes()
    signed = json.loads(raw)
    if sha(raw) != NAMED_SHA or signed["base_id"] != BASE:
        raise ValueError("expected the exact e049 named Bank A audit")
    result = {}
    for group, expected in PATHS.items():
        row = next(item for item in signed["named_paths"] if item["group"] == group and item["check"] == "setup" and
                   item["corner"] == "Slow 900mV 100C Model")
        detailed = root / "signoff/p1/bank-a" / row["report"]
        with detailed.open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != row["detail_sha256"]:
                raise ValueError(f"named e049 Bank A report changed for {group}")
        if tuple(row[key] for key in ("source", "target", "slack_ns")) != expected:
            raise ValueError(f"named e049 Bank A source, destination or slack changed for {group}")
        result[group] = row
    return result


def candidate(original):
    if sha(original) != PINS[BATCH]:
        raise ValueError("expected the exact e049 Bank A batch source")
    text = original.decode()
    text = replace(text, "    logic verification_pending, verify_operands_valid;",
                   "    logic verification_pending, verify_operands_valid, verify_compare_valid;")
    text = replace(text, "    wire [INDEX_BITS-1:0] head_index = verify_fifo[verify_head[INDEX_BITS-1:0]];",
                   "    wire [INDEX_BITS-1:0] head_index;")
    text = replace(text, "    wire [255:0] aligned_read;", """    wire [255:0] aligned_read;
    localparam bit LOCAL_VERIFY = MEM_WIDTH == 256 && BANK_BASE == 0 && INTERLEAVE_READS;
    wire verify_take = state == READBACK && verification_arrived && verify_head < verify_tail;
    wire verify_issue = verification_read && priority_accept;""")
    text = replace(text, "    // Select the ordered readback operands before the comparison.", """    // The pending return already owns a tag. Prefetch its successor alone,
    // so the wide data-pool lookup launches from only the registered tag.
    if (LOCAL_VERIFY) begin : local_verify_tag
        (* preserve *) logic [INDEX_BITS-1:0] ready_tag;
        wire [POOL_BITS-1:0] advanced_head = verify_head + 1'b1;
        assign head_index = ready_tag;
        always_ff @(posedge clk) begin
            if (verify_take && advanced_head < verify_tail)
                ready_tag <= verify_fifo[advanced_head[INDEX_BITS-1:0]];
            else if (verify_issue && (verify_take ? advanced_head == verify_tail : verify_head == verify_tail))
                ready_tag <= send_index;
        end
    end else begin : original_verify_tag
        assign head_index = verify_fifo[verify_head[INDEX_BITS-1:0]];
    end

    // Select the ordered readback operands before the comparison.""")
    before = """        verified_index <= verify_operands_index;
        for (int group = 0; group < 4; group++) begin
            mismatch_groups[group] <= group_mismatch(verify_expected[group*64 +: 64],
                verify_actual[group*64 +: 64], verify_keep[group*8 +: 8]);
        end
    end"""
    after = """    end

    if (LOCAL_VERIFY) begin : local_verify_compare
        (* preserve *) logic [31:0] byte_mismatch;
        logic [INDEX_BITS-1:0] compared_index;
        always_ff @(posedge clk) begin
            compared_index <= verify_operands_index;
            for (int lane = 0; lane < 32; lane++)
                byte_mismatch[lane] <= verify_keep[lane] &&
                                      (verify_expected[lane*8 +: 8] != verify_actual[lane*8 +: 8]);
            verified_index <= compared_index;
            for (int group = 0; group < 4; group++)
                mismatch_groups[group] <= |byte_mismatch[group*8 +: 8];
        end
        always_ff @(posedge clk or negedge reset_n) begin
            if (!reset_n) verify_compare_valid <= 0;
            else verify_compare_valid <= verify_operands_valid;
        end
    end else begin : original_verify_compare
        assign verify_compare_valid = verify_operands_valid;
        always_ff @(posedge clk) begin
            verified_index <= verify_operands_index;
            for (int group = 0; group < 4; group++) begin
                mismatch_groups[group] <= group_mismatch(verify_expected[group*64 +: 64],
                    verify_actual[group*64 +: 64], verify_keep[group*8 +: 8]);
            end
        end
    end"""
    text = replace(text, before, after)
    drain = "!verify_operands_valid && !verification_pending"
    if text.count(drain) != 2:
        raise ValueError("expected both e049 verification drain predicates")
    text = text.replace(drain, "!verify_operands_valid && !verify_compare_valid && !verification_pending")
    return replace(text, "            verification_pending <= verify_operands_valid;",
                   "            verification_pending <= verify_compare_valid;").encode()


def checked_candidate(original):
    changed = candidate(original)
    receipt = json.loads(RECEIPT.read_text())
    if receipt["base_id"] != BASE or receipt["candidate_sha256"] != sha(changed) or receipt["hardware_run"]:
        raise ValueError("e049 Bank A batch overlay differs from the checked regression")
    return {BATCH: changed}


def tag_schedule_check():
    """Cover every legal tag push/pop ordering for a complete eight-entry batch."""
    transitions = 0
    edge_refills = 0

    def visit(tags, head, tail, ready):
        nonlocal transitions, edge_refills
        if head < tail and ready != tags[head]:
            raise ValueError("registered tag differs from the authoritative queue")
        for issue, take in ((True, False), (False, True), (True, True)):
            if (issue and tail == len(tags)) or (take and head == tail):
                continue
            next_head, next_tail = head + take, tail + issue
            selected = ready
            if take and next_head < tail:
                selected = tags[next_head]
            elif issue and next_head == tail:
                selected = tags[tail]
                edge_refills += int(take)
            transitions += 1
            visit(tags, next_head, next_tail, selected)

    for tags in (tuple(range(8)), (0, 2, 5, 7)):
        visit(tags, 0, 0, None)
    return {"legal_issue_retire_transitions": transitions, "same_edge_final_pop_refills": edge_refills}


def testbench():
    if sha(BENCH.read_bytes()) != BENCH_SHA:
        raise ValueError("the base EMIF B and R scoreboard differs")
    donor = HAWKEYE / "tests/prores-lt-functional/p1-readback/stage.py"
    source = run_path(str(donor))["make_aw_directed"](BENCH.read_text())
    new_cases = """        // Corruption in the disabled byte is ignored.
        corrupt = 1;
        enqueue(0, 7'd70, 32'ha671_bc15, 32'hffff_fffe);
        retire(7'd70, 2'b00);

        // Flush a live comparison before a B response can become eligible.
        enqueue(64, 7'd71, 32'h2f21_a16b, '1);
        while (!dut.verify_operands_valid) @(negedge clk);
        @(negedge clk);
        if (bvalid) $fatal(1, "verification published a B before comparison retirement");
        #1 reset_n = 0;
        #1;
        if (bvalid || dut.verify_operands_valid || dut.verification_pending)
            $fatal(1, "raw reset did not cancel the comparison and any pending B response");
        repeat (3) @(negedge clk);
        reset_n = 1;
        for (int pause_cycle = 0; pause_cycle < 4; pause_cycle++) begin
            @(negedge clk);
            if (bvalid) $fatal(1, "old readback error survived into the new epoch");
        end
        corrupt = 0;
        enqueue(64, 7'd72, 32'hfe76_9a10, '1);
        retire(7'd72, 2'b00);
        if (!idle) $fatal(1, "fresh write after verification reset did not drain");
        $display("READBACK_MASK_RESET_PASS width=%0d interleaved=%b", MEM_WIDTH, INTERLEAVED);
"""
    source = replace(source, '        $display("HAWKEYE_EMIF_BATCH_PASS', new_cases + '        $display("HAWKEYE_EMIF_BATCH_PASS')
    source = replace(source, "        if (stalled && last_command !== command)", """        if (reset_n && dut.state == 2'd2 && dut.verify_head < dut.verify_tail &&
            dut.head_index != dut.verify_fifo[dut.verify_head[2:0]])
            $fatal(1, "prefetched verification tag disagrees with the authoritative FIFO head");
        if (reset_n && stalled && last_command !== command)""")
    module_unit = source[source.index("module hawkeye_emif_batch_test"):source.index("module hawkeye_emif_batch_tb")]
    instances = []
    units = []
    for variant in (0, 1):
        name = f"p1_e049_readback_test_{variant}"
        body = module_unit.replace("module hawkeye_emif_batch_test", f"module {name}")
        if variant:
            body = body.replace("    hawkeye_emif_batch #(", "    hawkeye_emif_batch_local_readback #(")
        for marker in ("READBACK_FULL_RATE", "VERIFY_TRACE", "READBACK_MASK_RESET_PASS", "HAWKEYE_EMIF_BATCH_PASS"):
            body = body.replace(f'"{marker} ', f'"{marker} variant={variant} ')
        units.append(body)
        for profile, (width, mode) in enumerate(((256, 1), (512, 1), (256, 0))):
            index = variant * 3 + profile
            instances.append(f"    {name} #(.MEM_WIDTH({width}), .INTERLEAVED(1'b{mode})) "
                             f"lane_{index} (.clk, .done(done[{index}]));\n")
    return "`timescale 1ns/1ps\n\n" + "".join(units) + """
module p1_e049_readback_tb;
    logic clk = 0;
    wire [5:0] done;
    always #3 clk = ~clk;
""" + "".join(instances) + """    initial begin
        wait (&done);
        $display("P1_E049_READBACK_PASS all_profiles=6");
        $finish;
    end
    initial begin
        #50000;
        $fatal(1, "e049 readback regression timed out");
    end
endmodule
"""


def verify_trace(trace):
    full = re.compile(r"READBACK_FULL_RATE variant=(\d) width=(256|512) interleaved=([01]) consecutive=8 alternating_errors=4 first_b_after_last_r=(\d+)")
    events = re.compile(r"VERIFY_TRACE variant=(\d) width=(256|512) interleaved=([01]) cycle=(\d+) state=([01]{8}) status=([01]{9}) read=([a-f0-9]+) write=([a-f0-9]+)")
    observed = {tuple(map(int, entry[:3])): int(entry[3]) for entry in full.findall(trace)}
    result = []
    for width, interleaved in ((256, 1), (512, 1), (256, 0)):
        profiles = [(variant, width, interleaved) for variant in (0, 1)]
        for variant, _, _ in profiles:
            if f"READBACK_MASK_RESET_PASS variant={variant} width={width} interleaved={interleaved}" not in trace:
                raise ValueError("missing masked write and live-reset scoreboard result")
        traces = [[entry[3:] for entry in events.findall(trace) if tuple(map(int, entry[:3])) == key] for key in profiles]
        latency = observed[profiles[1]] - observed[profiles[0]]
        if not all(traces) or latency != (width == 256 and interleaved == 1) or (latency == 0 and traces[0] != traces[1]):
            raise ValueError(f"unexpected native or B latency changes at {width} interleaved={interleaved}")
        ordered = {}
        for name, valid, payload in (("write", 5, 2), ("read", 4, 3)):
            sequences = []
            for model in traces:
                previous = None
                sequence = []
                for entry in model:
                    current = entry[payload] if entry[1][valid] == "1" else None
                    if current is not None and current != previous:
                        sequence.append(current)
                    previous = current
                sequences.append(sequence)
            if sequences[0] != sequences[1] or not sequences[0]:
                raise ValueError(f"AXI {name} payload or ordering changed at {width} interleaved={interleaved}")
            ordered[f"ordered_{name}_responses"] = len(sequences[0])
        result.append({"native_width": width, "interleaved": bool(interleaved), "identical_inactive_trace": latency == 0,
                       "control_last_native_read_to_first_b": observed[profiles[0]],
                       "candidate_last_native_read_to_first_b": observed[profiles[1]], "additional_drain_cycles": latency,
                       "consecutive_readbacks": 8, "alternating_faults": 4, "masked_write_and_live_reset": True, **ordered})
    if trace.count("HAWKEYE_EMIF_BATCH_PASS variant=") != 6:
        raise ValueError("original B/R ordering, hold, range and fault scoreboard did not pass for all six instances")
    return result


def compare(root, output, verilator):
    paths = evidence(root)
    original, _ = exact_sources(root)
    changed = candidate(original[BATCH])
    output.mkdir()
    retimed = output / "hawkeye_emif_batch_local_readback.sv"
    retimed.write_text(replace(changed.decode(), "module hawkeye_emif_batch #(", "module hawkeye_emif_batch_local_readback #("))
    (output / "hawkeye_emif_batch.sv").write_bytes(changed)
    bench = output / "p1_e049_readback_tb.sv"
    bench.write_text(testbench())
    tool = Path(shutil.which(verilator) or verilator).resolve(strict=True)
    environment = run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))["verilator_environment"](tool)
    sources = [root / "paired/model-project" / name for name in (BRIDGE, READ_WINDOW, MUX, BATCH)]
    simulate(tool, environment, output / "directed", bench, ["-Wno-DECLFILENAME", "-Wno-UNSIGNED", "-DHAWKEYE_EMIF_VERIFY_TRACE"],
             [*sources, retimed], "P1_E049_READBACK_PASS ")
    trace = (output / "directed/run.log").read_text()
    result = {"base_id": BASE, "scope": "e049 Bank A verification head-tag and masked byte comparison retiming",
              "control_named_paths": paths, "named_audit_sha256": NAMED_SHA, "control_batch_sha256": PINS[BATCH],
              "support_sha256": {name: PINS[name] for name in (BRIDGE, READ_WINDOW, MUX)}, "candidate_sha256": sha(changed),
              "base_scoreboard_sha256": BENCH_SHA, "derived_testbench_sha256": sha(bench.read_bytes()),
              "trace_sha256": sha(trace.encode()), "tag_schedule_check": tag_schedule_check(),
              "profiles": verify_trace(trace), "hardware_run": False,
              "candidate_routed_timing_measured": False}
    (output / RECEIPT.name).write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result["profiles"], indent=2))


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("preview", "compare"))
    parser.add_argument("root", type=lambda value: Path(value).resolve())
    parser.add_argument("output", type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    if args.action == "preview":
        paths = evidence(args.root)
        original, _ = exact_sources(args.root)
        update = candidate(original[BATCH])
        with args.output.open("xb") as destination:
            destination.write(update)
        print(json.dumps({"paths": paths, "candidate_sha256": sha(update)}, indent=2))
    else:
        compare(args.root, args.output, args.verilator)
