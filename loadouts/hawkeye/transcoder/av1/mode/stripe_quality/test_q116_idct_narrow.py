#!/usr/bin/env python3
"""Compare narrow inverse DCT stages with both RTL references and stock libaom."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path
import shlex

from prove_q116_idct_width import LINE, proof
from replay_wide_av1_transport import HAWKEYE, replace
from stage_q116_idct_narrow import DATA_BITS, FULL_LINE, WEIGHT_BITS, sources
from test_p1_q116_idct import HERE, LINE_SYMBOL, QUALITY, SQUARE_SYMBOL, simulation


def miter_source():
    existing = (HERE / f"{LINE_SYMBOL}.sv").read_text()
    bench = replace(existing, "    av1_idct_interleaved_line #(.SIZE(SIZE)) dut (.*);", """    av1_idct_interleaved_line #(.SIZE(SIZE)) dut (.*);

    logic wide_ready, wide_valid;
    value_t wide_coeff [0:SIZE-1];
    av1_idct_interleaved_line_wide_reference #(.SIZE(SIZE)) wide (
        .clk, .rst, .in_valid, .in_ready(wide_ready), .in_samples,
        .out_valid(wide_valid), .out_ready, .out_coeff(wide_coeff)
    );

    always @(posedge clk) begin
        if (!rst) begin
            if ({in_ready, out_valid, dut.issue_valid, dut.operand_valid, dut.result_valid} !==
                {wide_ready, wide_valid, wide.issue_valid, wide.operand_valid, wide.result_valid})
                $fatal(1, "narrow inverse DCT changed the wide stage or port timing");
            if (dut.result_valid && (dut.result_slot !== wide.result_slot || dut.writeback !== wide.writeback))
                $fatal(1, "narrow and wide inverse stage writebacks differ");
            if (out_valid && out_coeff !== wide_coeff)
                $fatal(1, "narrow and wide inverse outputs differ");
        end
    end
""")
    bench = replace(bench, "                case (block % 8)", "                case (block % 16)")
    bench = replace(bench, "                    default: sample_bits[lane] = value_t'($signed(16'($urandom)));", """                    4: sample_bits[lane] = -20'sd32768;
                    5: sample_bits[lane] = 20'sd32767;
                    6: sample_bits[lane] = lane % 3 == 0 ? -20'sd32768 : 20'sd32767;
                    7: sample_bits[lane] = lane % 3 == 0 ? 20'sd32767 : -20'sd32768;
                    default: sample_bits[lane] = value_t'($signed(16'($urandom)));""")
    return replace(bench, "    initial begin\n        repeat (2) @(negedge clk);", """    initial begin
        int seed = 116;
        void'($urandom(seed));
        repeat (2) @(negedge clk);""")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("output", type=lambda path: Path(path).resolve())
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--libaom", required=True, type=lambda path: Path(path).resolve(strict=True))
    args = parser.parse_args()
    args.project = args.project.resolve(strict=True)
    bounds = proof(args.project)
    candidate = sources(args.project)[FULL_LINE]
    args.output.mkdir(mode=0o700)
    narrow_line = args.output / Path(FULL_LINE).name
    narrow_line.write_bytes(candidate)
    miter_line = args.output / "miter" / narrow_line.name
    miter_line.parent.mkdir()
    wide = replace(LINE.read_text(), "module av1_idct_interleaved_line #(",
                   "module av1_idct_interleaved_line_wide_reference #(")
    miter_line.write_text(candidate.decode() + "\n// verilator lint_off DECLFILENAME\n" + wide +
                          "\n// verilator lint_on DECLFILENAME\n")
    bench = args.output / f"{LINE_SYMBOL}.sv"
    bench.write_text(miter_source())
    tools = run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))
    tool = tools["resolve_tool"](args.verilator)
    environment = tools["verilator_environment"](tool)
    linker = f"{shlex.quote(str(args.libaom))} -lm -lpthread"
    # The proof covers the sign extension bits left unused by the narrow ports.
    unused_sign_extension = "-Wno-UNUSEDSIGNAL"

    results = {}
    for size, stages, peak in ((16, 7, 456), (32, 9, 1296)):
        line = simulation(tool, environment, args.output / f"line-{size}", LINE_SYMBOL, size, (miter_line, bench),
                          ("--binary", "--timing", "-Wno-BLKSEQ", unused_sign_extension))
        if line["compared_stages"] != 160 * 4 * stages or line["compared_lanes"] != size * line["compared_stages"] or not line["stalled_outputs"]:
            raise ValueError("missing full-range stage or stall coverage")
        square_files = (narrow_line, args.project / Path(FULL_LINE).parent / "av1_dct_square_core.sv",
                        QUALITY / f"{SQUARE_SYMBOL}.sv", QUALITY / f"{SQUARE_SYMBOL}_tb.cpp")
        square = simulation(tool, environment, args.output / f"square-{size}", SQUARE_SYMBOL, size, square_files,
                            ("--cc", "--exe", "--build", "-CFLAGS", f"-DFDCT_SIZE={size}", "-LDFLAGS", linker,
                             unused_sign_extension))
        if (square["checked_pixels"] != 256 * size * size or square["peak_no_stall_cycles"] != peak or not square["output_stalls"]):
            raise ValueError("the square inverse DCT coverage, rate or stalls differ")
        results[size] = {"full_range_wide_and_sequential_rtl_miter": line, "stock_libaom_pixels": square}

    receipt = {"scope": "Proof-gated q116 inverse DCT 17x14 multiply experiment", "routed": False, "physical": False,
               "multiplier_bits": [DATA_BITS, WEIGHT_BITS], "proof": bounds,
               "overrides_sha256": {FULL_LINE: sha256(candidate).hexdigest()},
               "testbench_sha256": sha256(bench.read_bytes()).hexdigest(),
               "libaom_sha256": sha256(args.libaom.read_bytes()).hexdigest(), "results": results}
    (args.output / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")


if __name__ == "__main__":
    main()
