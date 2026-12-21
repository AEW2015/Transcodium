#!/usr/bin/env python3
"""Generate an isolated, source-pinned I16 SIGN-to-FIRST turnover overlay."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
RESIDUAL = HERE.parents[2] / "residual"
sys.path.insert(0, str(HERE.parent / "level_turnover"))
from stage_level_turnover import change, level


BASE_LEVEL = "avc_cabac_i16_dc_level.sv"
CHAIN_LEVEL = "avc_cabac_i16_chain_level.sv"
PINS = {
    BASE_LEVEL: "a15659a069992ddc86b5deb2904c71463f16984cb273d43e5615367986ea8bde",
    "avc_cabac_i16_luma_dc.sv": "b06917349fcd30d9eaa39dd21ab1323697af494aff2d1461eed8f8b8b7a4b73c",
    "avc_cabac_i16_luma_ac.sv": "0f7030a8508d0efa2b3039779f77765c40803a7d1d8bc4b24588cc84405c80e6",
}
TURNOVER_SHA = "36ed83275b6daf46853e5b709fd5c255a29987ccc2208440b7bea0b9e25a73b9"


def digest(data):
    return sha256(data).hexdigest()


def chain_level(text):
    text = change(text, "module avc_cabac_i16_dc_level", "module avc_cabac_i16_chain_level")
    text = change(text, "    output logic                    bin_req_valid,", """    // The block owner guarantees another marked position unless this level fails.
    input  logic                    next_valid,

    output logic                    bin_req_valid,""")
    text = change(text, "    logic [3:0] escape_count;", """    logic [3:0] escape_count;
    logic [4:0] equal_one, greater_one;
    logic [8:0] next_first_one, next_first_larger;
    logic [8:0] next_unary_one, next_unary_larger;
    logic stored_error;

    function automatic logic [8:0] first_for(input logic [4:0] eq1, gt1);
        return LEVEL_BASE + (gt1 != 0 ? 9'd0 : 9'd1 + (eq1 >= 3 ? 9'd3 : 9'(eq1)));
    endfunction

    function automatic logic [8:0] unary_for(input logic [4:0] gt1);
        return LEVEL_BASE + 9'd5 + (gt1 >= 4 ? 9'd4 : 9'(gt1));
    endfunction""")
    text = change(text, "    assign in_ready = !rst && state == IDLE;", """    // Forward the held sign response to the owner. The response may retire only
    // with coefficient credit, so no transient value can be lost or reordered.
    wire returning_sign = !rst && state == RESPONSE && bin_kind == SIGN && bin_rsp_valid;
    wire magnitude_one = magnitude == 16'd1;
    wire sign_error = bin_rsp_error || magnitude > 16'd32768 || (magnitude == 16'd32768 && !bin_rsp_value);
    wire chain_offer = returning_sign && out_ready && next_valid && !sign_error;
    wire [8:0] chain_first = magnitude_one ? next_first_one : next_first_larger;
    wire [8:0] chain_unary = magnitude_one ? next_unary_one : next_unary_larger;

    assign in_ready = !rst && state == IDLE;""")
    text = change(text, "    assign bin_rsp_ready = !rst && state == RESPONSE;",
                  "    assign bin_rsp_ready = !rst && state == RESPONSE && (bin_kind != SIGN || out_ready);")
    text = change(text, "    assign bin_req_valid = !rst && (state == REQUEST || next_offer);",
                  "    assign bin_req_valid = !rst && (state == REQUEST || next_offer || chain_offer);")
    text = change(text, "    assign offer_kind = next_offer ? next_kind : bin_kind;",
                  "    assign offer_kind = chain_offer ? FIRST : next_offer ? next_kind : bin_kind;")
    text = change(text, "    assign out_valid = !rst && state == OUTPUT;", """    assign out_valid = !rst && (state == OUTPUT || returning_sign);
    assign out_error = returning_sign ? sign_error : stored_error;
    assign out_level = returning_sign && !sign_error ? (bin_rsp_value ? -$signed(magnitude) : $signed(magnitude)) : 16'sd0;""")
    text = change(text, "    assign bin_req_context = offer_kind == FIRST ? first_context : offer_kind == UNARY ? continuation_context : 9'd0;",
                  """    assign bin_req_context = chain_offer ? chain_first : offer_kind == FIRST ? first_context :
                              offer_kind == UNARY ? continuation_context : 9'd0;""")
    text = change(text, "        end else begin\n            case (state)", """        end else begin
            // Prepare both next-context branches when SIGN issues. Any response
            // stall leaves these registers intact until the current level retires.
            if (bin_req_valid && bin_req_ready && offer_kind == SIGN) begin
                next_first_one <= first_for(equal_one + 5'd1, greater_one);
                next_first_larger <= first_for(equal_one, greater_one + 5'd1);
                next_unary_one <= unary_for(greater_one);
                next_unary_larger <= unary_for(greater_one + 5'd1);
            end
            case (state)""")
    text = change(text, """                    out_error <= exceeded_count;
                    out_level <= 0;
                    first_context <= LEVEL_BASE + (in_gt1 != 0 ? 9'd0 : 9'd1 + (in_eq1 >= 3 ? 9'd3 : 9'(in_eq1)));
                    continuation_context <= LEVEL_BASE + 9'd5 + (in_gt1 >= 4 ? 9'd4 : 9'(in_gt1));""", """                    stored_error <= exceeded_count;
                    equal_one <= in_eq1;
                    greater_one <= in_gt1;
                    first_context <= first_for(in_eq1, in_gt1);
                    continuation_context <= unary_for(in_gt1);""")
    text = change(text, "                RESPONSE: if (bin_rsp_valid) begin", "                RESPONSE: if (bin_rsp_valid && bin_rsp_ready) begin")
    text = change(text, "                    if (bin_rsp_error) begin", "                    if (bin_rsp_error && bin_kind != SIGN) begin")
    text = change(text, """                        SIGN: begin
                            if (magnitude > 16'd32768 || (magnitude == 16'd32768 && !bin_rsp_value))
                                out_error <= 1;
                            else
                                out_level <= bin_rsp_value ? -$signed(magnitude) : $signed(magnitude);
                            state <= OUTPUT;
                        end""", """                        SIGN: begin
                            state <= IDLE;
                            if (chain_offer) begin
                                // The block owner consumes this level and the
                                // bridge can accept FIRST on the same edge.
                                state <= bin_req_ready ? RESPONSE : REQUEST;
                                bin_kind <= FIRST;
                                first_context <= chain_first;
                                continuation_context <= chain_unary;
                                equal_one <= equal_one + 5'(magnitude_one);
                                greater_one <= greater_one + 5'(!magnitude_one);
                                magnitude <= 16'd1;
                                escape_count <= 0;
                            end
                        end""")
    return text.replace("out_error <= 1;", "stored_error <= 1;")


def block_owner(text, is_dc):
    text = change(text, "    logic signed [15:0] level_value;", """    logic signed [15:0] level_value;
    logic [4:0] remaining_levels;""")
    text = change(text, "    avc_cabac_i16_dc_level", "    avc_cabac_i16_chain_level")
    if is_dc:
        text = change(text, "    logic [4:0] equal_one, greater_one;", "    logic [4:0] map_nonzero;")
        text = change(text, ".out_last(), .out_nonzero()", ".out_last(), .out_nonzero(map_nonzero)")
        text = change(text, ".in_eq1(equal_one), .in_gt1(greater_one),", ".in_eq1(5'd0), .in_gt1(5'd0), .next_valid(remaining_levels > 5'd1),")
        text = change(text, "                    equal_one <= 0;\n                    greater_one <= 0;",
                      "                    remaining_levels <= map_nonzero;")
        text = change(text, """                    if (level_value == 1 || level_value == -1)
                        equal_one <= equal_one + 5'd1;
                    else
                        greater_one <= greater_one + 5'd1;""", "                    remaining_levels <= remaining_levels - 5'd1;")
        return change(text, "phase <= level_error || after_level == 0 ? EMIT : LEVEL_START;",
                      "phase <= level_error || after_level == 0 ? EMIT : LEVEL_WAIT;")
    text = change(text, "    logic [4:0] magnitude_one, magnitude_greater;\n", "")
    text = change(text, ".in_eq1(magnitude_one), .in_gt1(magnitude_greater),",
                  ".in_eq1(5'd0), .in_gt1(5'd0), .next_valid(remaining_levels > 5'd1),")
    text = change(text, "                    magnitude_one <= 0;\n                    magnitude_greater <= 0;",
                  "                    remaining_levels <= map_nonzero;")
    text = change(text, """                    if (level_value == 1 || level_value == -1)
                        magnitude_one <= magnitude_one + 5'd1;
                    else
                        magnitude_greater <= magnitude_greater + 5'd1;""", "                    remaining_levels <= remaining_levels - 5'd1;")
    return change(text, "state <= level_error || after_level == 0 ? EMIT : LEVEL_START;",
                  "state <= level_error || after_level == 0 ? EMIT : LEVEL_WAIT;")


def controls():
    controls = {}
    for name, expected in PINS.items():
        body = (RESIDUAL / name).read_bytes()
        if digest(body) != expected:
            raise ValueError(f"I16 control source differs for {name}")
        controls[name] = body.decode()
    turnover = level(controls.pop(BASE_LEVEL))
    if digest(turnover.encode()) != TURNOVER_SHA:
        raise ValueError("generated intra-coefficient turnover does not match the sealed control")
    return turnover, controls


def sources():
    turnover, owners = controls()
    return {CHAIN_LEVEL: chain_level(turnover).encode(),
            **{name: block_owner(body, name.endswith("_dc.sv")).encode() for name, body in owners.items()}}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = sources()
    args.output.mkdir(mode=0o700)
    for name, body in result.items():
        (args.output / name).write_bytes(body)
        print(name, digest(body))


if __name__ == "__main__":
    main()
