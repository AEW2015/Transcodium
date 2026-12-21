#!/usr/bin/env python3
"""Compare the exact native Bank A command boundary through calibration loss."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
from runpy import run_path

from stage import replace
from stage_c2h_ar import HERE, checked_deck, digest
from stage_c8_bank_a_calibration_admission import BASE, BUFFER, CONTROL, EMIF, candidate, checked_sources
from stage_c8_bank_a_native_release import BENCH, test_module
from stage_read_token import simulate


def testbench(output):
    source = replace(BENCH.read_text(), "module bank_a_native_release_tb;", f"module {output.stem};")
    source = replace(source, "    logic [31:0] random_word", "    int maximum_owned, recovered_losses;\n"
                     "    logic [1:0] accepted_now;\n    logic [31:0] random_word")
    source = replace(source, "                if (pending.size() > 3)",
                     "                if (port == 1 && pending.size() > maximum_owned) maximum_owned = pending.size();\n"
                     "                if (pending.size() > 3)")
    start = source.index("    task automatic release_with_offer")
    stop = source.index("    task automatic fill_under_stall", start)
    source = source[:start] + """    task automatic release_bank;
        @(negedge clk);
        cal_success = 1;
        cal_failed = 0;
        hmc_ready = 1;
        phy_reset_n = 1;
        repeat (4) step();
        if (public_ready !== 2'b11 || native_ready !== 2'b11 || txn_ready !== 2'b11)
            $fatal(1, "settled native Bank A did not accept work");
        compare_warm = 1;
    endtask

    task automatic lose_calibration(input bit use_failure, input bit cancel);
        compare_warm = 0;
        hmc_ready = 1;
        cal_failed = use_failure;
        cal_success = use_failure;
        txn_valid = 2'b11;
        payload(27654);
        #1;
        if ((|hmc_read) || (|hmc_write) || (|txn_ready) || (|public_ready) || (|idle))
            $fatal(1, "raw loss did not immediately stop HMC and external acceptance");
        step();
        txn_valid = 0;
        if (!candidate.a_launch_spill) $fatal(1, "replacement on the loss edge was not held privately");
        repeat (4) begin
            step();
            if (!candidate.a_launch_spill || (|hmc_read) || (|hmc_write) || (|idle))
                $fatal(1, "suspended command escaped or disappeared");
        end
        if (cancel) begin
            phy_reset_n = 0;
            step();
            if (candidate.a_launch_spill || idle !== 2'b11)
                $fatal(1, "PHY reset did not cancel the queued spill and owner");
        end else recovered_losses++;
        release_bank();
        compare_warm = 0;
        repeat (8) step();
        if (idle !== 2'b11 || candidate.a_launch_spill)
            $fatal(1, "all three native commands did not drain after recovery");
        compare_warm = 1;
    endtask

""" + source[stop:]
    # Recovery can change internal ownership on its first edge. The independent
    # ordered scoreboards remain enabled there, and the cycle miter resumes once drained.
    source = replace(source, "        compare_warm = 1;\n    endtask\n\n    task automatic lose_calibration",
                     "    endtask\n\n    task automatic lose_calibration")
    source = replace(source, "        release_with_offer(320);", "        release_bank();\n        compare_warm = 1;")
    start = source.index("        fill_under_stall(610);")
    stop = source.index("        for (int index = 0; index < 4096; index++)", start)
    source = source[:start] + """        fill_under_stall(610);
        lose_calibration(1, 0);
        fill_under_stall(731);
        lose_calibration(0, 0);
        fill_under_stall(1880);
        lose_calibration(1, 1);
        compare_warm = 0;

""" + source[stop:]
    source = replace(source, """            if (txn_valid[0] && txn_ready[0]) begin
                step();
                txn_valid = 0;
            end else step();
        end
        txn_valid = 0;
        hmc_ready = 1;
        cal_success = 1;
        cal_failed = 0;
        repeat (6) step();""", """            accepted_now = txn_valid & txn_ready;
            step();
            txn_valid &= ~accepted_now;
        end
        hmc_ready = 1;
        cal_success = 1;
        cal_failed = 0;
        while (txn_valid != 0) begin
            #1;
            accepted_now = txn_valid & txn_ready;
            step();
            txn_valid &= ~accepted_now;
        end
        repeat (8) step();""")
    start = source.index("        fill_under_stall(1880);\n        compare_warm = 0;")
    stop = source.index("        $finish;", start)
    source = source[:start] + """        for (int port = 0; port < 2; port++)
            if (accepted[port] != retired[port] + discarded[port] || discarded[port] != 3 ||
                retired[port] < 1000 || fault_with_debt[port] < 13 || accepted[port] != accepted[0])
                $fatal(1, "incomplete full-rate, reset or calibration coverage on port %0d", port);
        if (maximum_owned != 3 || recovered_losses != 2)
            $fatal(1, "the test did not saturate the boundary and recover both kinds of calibration loss");
        $display("BANK_A_CAL_ADMISSION_PASS accepted=%0d retired=%0d canceled=%0d warm=%0d max_debt=%0d losses=%0d",
                 accepted[1], retired[1], discarded[1], peak_run[1], maximum_owned, recovered_losses);
""" + source[stop:]
    output.write_text(source)


def compare(project, output, verilator):
    _, sources = checked_deck(project, BASE)
    old = sources[EMIF].decode()
    revised = candidate(sources)
    new = revised.decode().replace("hawkeye_emif_registered_launch", "hawkeye_emif_calibration_admission_launch")
    begin = "// verilator lint_off DECLFILENAME\n// Keep native read/write strobes"
    output.mkdir()
    rtl = output / "bank_a_commands.sv"
    rtl.write_text(test_module(old, "control") + test_module(new, "candidate") + old[old.index(begin):] + new[new.index(begin):])
    bench = output / "bank_a_calibration_admission_tb.sv"
    testbench(bench)
    tool = Path(verilator).resolve(strict=True)
    environment = run_path(str(HERE.parents[1] / "hevc-native-replay/replay.py"))["verilator_environment"](tool)
    marker = "BANK_A_CAL_ADMISSION_PASS "
    line = simulate(tool, environment, output / "directed", bench, ["-Wno-DECLFILENAME"], [project / BUFFER, rtl], marker)
    observed = {key: int(value) for key, value in re.findall(r"(\w+)=(\d+)", line)}
    result = {"scope": "P4 Bank A local calibration admission with immediate hardware stop and ordered spill",
              "parent_base_id": BASE, "physical_hardware": False, "routed_timing_measured": False,
              "control_sha256": CONTROL, "candidate_sha256": digest(revised),
              "source_bench_sha256": digest(bench.read_bytes()), "rtl_test_module_sha256": digest(rtl.read_bytes()),
              "warm_launch_streak": observed["warm"], "maximum_owned_commands": observed["max_debt"],
              "overflow_calibration_losses_exercised": observed["losses"], "observed": observed}
    receipt = output / "result.json"
    receipt.write_text(json.dumps(result, indent=2) + "\n")
    checked_sources(sources, receipt)
    print(receipt)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--verilator", required=True)
    args = parser.parse_args()
    compare(args.project.resolve(), args.output.resolve(), args.verilator)
