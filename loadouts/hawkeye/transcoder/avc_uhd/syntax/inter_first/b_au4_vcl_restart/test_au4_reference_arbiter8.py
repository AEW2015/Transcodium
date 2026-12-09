#!/usr/bin/env python3
"""Verify the eight-client variant with the original ordered-request scoreboard."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import re
from runpy import run_path
import subprocess

from stage_au4_reference_arbiter8 import ARBITER, CONTROL, CONTROL_SHA256, HERE, replace, source


BENCH = HERE / "test_au4_reference_arbiter4.cpp"
BENCH_SHA256 = "d5ec5fb89142084cac02e2afc656a956ed10f03fa54ff5245593592e8d564e70"
CONTROL_RECEIPT = HERE / "sony-packed-reference-arbiter4-test.json"
CONTROL_RECEIPT_SHA256 = "7864671629191e2d3d5730faf6565fca3f5bbd8190512660f0992ff5e079a0bd"
CASES = HERE / "reference_arbiter8_cases.cpp.inc"


def testbench():
    before = BENCH.read_bytes()
    if sha256(before).hexdigest() != BENCH_SHA256 or sha256(CONTROL_RECEIPT.read_bytes()).hexdigest() != CONTROL_RECEIPT_SHA256:
        raise ValueError("the original four-client scoreboard or its receipt differs")
    text = before.decode().replace(CONTROL, ARBITER)
    harness, main = text.split("\nvoid transaction_check() {", 1)
    _, main = main.split("\nint main() try {", 1)
    harness = replace(harness, "std::array<unsigned, 4> outstanding{}, issued{};",
                      "std::array<unsigned, 8> outstanding{}, issued{};")
    harness = replace(harness, "    unsigned commands = 0, responses = 0, peak = 0, paired = 0, paired_full = 0;",
                      """    unsigned commands = 0, responses = 0, peak = 0, paired = 0, paired_full = 0;
    unsigned stalled_commands = 0, stalled_returns = 0;
    bool held = false;
    uint32_t held_address = 0;
    unsigned held_handle = 0;""")
    harness = replace(harness, "        outstanding = {};", "        outstanding = {};\n        held = false;")
    harness = replace(harness, "    static unsigned handle(unsigned lane) { return 0x3210 + lane; }",
                      "    unsigned handle(unsigned lane) const { return 0x8000 | ((lane + 1) << 11) | (issued[lane] & 0x7ff); }")
    harness = replace(harness, """        dut.client_read_handle = 0;
        for (unsigned index = 0; index < 4; ++index) {
            dut.client_read_address[index] = address(index);
            dut.client_read_handle |= uint64_t(handle(index)) << (16 * index);
        }""", """        for (unsigned word = 0; word < 4; ++word)
            dut.client_read_handle[word] = handle(2 * word) | (uint32_t(handle(2 * word + 1)) << 16);
        for (unsigned index = 0; index < 8; ++index)
            dut.client_read_address[index] = address(index);""")
    harness = replace(harness, "        const auto full_before = pending.size() == 16;", """        if (held)
            require(dut.ddr_read_valid && dut.ddr_read_address == held_address && dut.ddr_read_handle == held_handle,
                    "a held DDR command changed while backpressured");
        held = dut.ddr_read_valid && !command_ready;
        if (held) {
            held_address = dut.ddr_read_address;
            held_handle = dut.ddr_read_handle;
            ++stalled_commands;
        }
        if (result_valid && !dut.ddr_response_ready) ++stalled_returns;
        const auto full_before = pending.size() == 32;""")
    harness = replace(harness, "pending.size() <= 16", "pending.size() <= 32")
    return (harness + "\n" + CASES.read_text() + "\n}\n\nint main() try {" + main).encode()


def run(output, verilator):
    rtl, cpp = source(), testbench()
    output.mkdir()
    design, bench = output / f"{ARBITER}.sv", output / "scoreboard.cpp"
    design.write_bytes(rtl)
    bench.write_bytes(cpp)
    tools = run_path(str(next(folder for folder in HERE.parents if folder.name == "hawkeye") /
                         "tests/hevc-native-replay/replay.py"))
    tool = tools["resolve_tool"](verilator)
    environment = tools["verilator_environment"](tool)
    obj = output / "obj"
    with (output / "build.log").open("xb") as log:
        subprocess.run([tool, "--cc", "--exe", "--build", "-j", "1", "--Wall", "--top-module", ARBITER,
                        "--Mdir", obj, design, bench], env=environment, stdout=log, stderr=subprocess.STDOUT,
                       check=True, timeout=180)
    test = subprocess.run([obj / f"V{ARBITER}"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          check=True, text=True, timeout=30)
    (output / "run.log").write_text(test.stdout)
    checks = {}
    for key in ("EXACT", "BARRIER", "FAULTS"):
        line, = re.findall(rf"^REFERENCE_ARBITER_{key} (.+)$", test.stdout, re.M)
        checks[key.lower()] = {name: int(value) for name, value in re.findall(r"(\w+)=(\d+)", line)}
    record = {"schema": "hawkeye-avc-uhd-packed-reference-arbiter8-directed-v1",
              "scope": "eight-client ordered DDR arbiter compared with the independent four-client scoreboard expanded to eight lanes",
              "physical_hardware": False, "model_only": True, "ordered_global_tags": 32, "credits_per_lane": 4,
              "control_rtl_sha256": CONTROL_SHA256, "control_testbench_sha256": BENCH_SHA256,
              "control_receipt_sha256": CONTROL_RECEIPT_SHA256, "rtl_sha256": sha256(rtl).hexdigest(),
              "testbench_sha256": sha256(cpp).hexdigest(), "cases_sha256": sha256(CASES.read_bytes()).hexdigest(),
              "stdout_sha256": sha256(test.stdout.encode()).hexdigest(), **checks}
    (output / "result.json").write_text(json.dumps(record, indent=2) + "\n")
    print(output / "result.json")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("output", type=lambda path: Path(path).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    run(args.output, args.verilator)
