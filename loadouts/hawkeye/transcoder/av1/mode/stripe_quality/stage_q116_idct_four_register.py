#!/usr/bin/env python3
"""Stage a whole-vector register before the narrow inverse DCT's lane routing."""

from argparse import ArgumentParser
from pathlib import Path

from replay_wide_av1_transport import replace
from stage_p1_q116_idct import LINE, SQUARE
from stage_p1_wide_av1 import sha


CONTROL_SHA = {
    LINE: "a57babcec5c054c61a3b2177c3eda9436f0d67d7c8cf60bd36122d9f8526d247",
    SQUARE: "ba6ad26d53cdfa214a7becc9f387f72446bd358fb8b7b5933705b1bada1b70c7",
}


def sources(project):
    control = {name: (project / name).read_bytes() for name in CONTROL_SHA}
    if {name: sha(data) for name, data in control.items()} != CONTROL_SHA:
        raise ValueError("the 17×14 q116 inverse DCT differs from the exact control")

    module = "module av1_idct_interleaved_line"
    prefix, inverse = control[LINE].decode().split(module, 1)
    prefix = replace(prefix, "a three-register butterfly.", "a four-register butterfly.")
    inverse = replace(inverse, "    slot_t operand_slot, result_slot;",
                      "    slot_t selected_slot, operand_slot, result_slot;")
    inverse = replace(inverse, "    logic [STAGE_BITS-1:0] issue_stage;",
                      "    logic [STAGE_BITS-1:0] issue_stage, selected_stage;")
    inverse = replace(inverse, "    logic operand_valid, operand_last, result_valid, result_last;",
                      "    logic selected_valid, selected_last, operand_valid, operand_last, result_valid, result_last;")
    inverse = replace(inverse, "    value_t active_vector [0:SIZE-1], writeback [0:SIZE-1];",
                      "    value_t selected_vector [0:SIZE-1], writeback [0:SIZE-1];")
    inverse = replace(inverse, "        assign active_vector[lane] = coefficients[issue_slot];", """        // Isolate the local slot mux from the following cross-lane stage mux.
        always_ff @(posedge clk) begin
            if (issue_valid) selected_vector[lane] <= coefficients[issue_slot];
        end""")
    inverse = replace(inverse, """            assign a_source[step] = active_vector[ADDRESS_BITS'(OP.a)];
            assign b_source[step] = active_vector[ADDRESS_BITS'(OP.b)];""", """            assign a_source[step] = selected_vector[ADDRESS_BITS'(OP.a)];
            assign b_source[step] = selected_vector[ADDRESS_BITS'(OP.b)];""")
    issue_operands = """            if (issue_valid) begin
                operand_a <= a_source[issue_stage];
                operand_b <= b_source[issue_stage];
                operand_kind <= kind[issue_stage];
                operand_weight_a <= weight_a[issue_stage];
                operand_weight_b <= weight_b[issue_stage];
            end"""
    inverse = replace(inverse, issue_operands,
                      issue_operands.replace("issue_valid", "selected_valid").replace("issue_stage", "selected_stage"))
    inverse = replace(inverse, "            operand_valid <= 1'b0;",
                      "            selected_valid <= 1'b0;\n            operand_valid <= 1'b0;")
    inverse = replace(inverse, "            operand_valid <= issue_valid;",
                      "            selected_valid <= issue_valid;\n            operand_valid <= selected_valid;")
    inverse = replace(inverse, """                operand_slot <= issue_slot;
                operand_last <= final_issue;""", """                selected_slot <= issue_slot;
                selected_stage <= issue_stage;
                selected_last <= final_issue;""")
    inverse = replace(inverse, """            if (operand_valid) begin
                result_slot <= operand_slot;""", """            if (selected_valid) begin
                operand_slot <= selected_slot;
                operand_last <= selected_last;
            end
            if (operand_valid) begin
                result_slot <= operand_slot;""")
    return {LINE: (prefix + module + inverse).encode(), SQUARE: control[SQUARE]}


def line_testbench(original):
    extended = replace(original, "repeat (4 * STAGES + 2)", "repeat (4 * STAGES + 3)")
    extended = replace(extended, "!dut.result_valid || !dut.operand_valid",
                       "!dut.result_valid || !dut.operand_valid || !dut.selected_valid")
    return replace(extended, "out_valid || dut.operand_valid || dut.result_valid",
                   "out_valid || dut.selected_valid || dut.operand_valid || dut.result_valid")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("narrow_project", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    files = sources(args.narrow_project)
    args.output.mkdir(mode=0o700)
    for relative, data in files.items():
        path = args.output / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        print(path)
