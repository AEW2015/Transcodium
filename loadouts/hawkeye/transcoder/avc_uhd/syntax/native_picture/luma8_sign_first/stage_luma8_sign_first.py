#!/usr/bin/env python3
"""Stage source-pinned LUMA8 SIGN-to-FIRST turnover on the native Sony deck."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
AVC = HERE.parents[2]
OWNER = "avc_cabac_luma8_residual.sv"
LEVEL = "avc_cabac_i16_dc_level.sv"
I16_CHAIN = "avc_cabac_i16_chain_level.sv"
CHAIN = "avc_cabac_luma8_chain_level.sv"
BASE = HERE.parent / "header_lookahead/sony-au0-header-lookahead-i16-pair-vcl4.json"
sys.path[:0] = [str(HERE.parent / name) for name in ("luma8_map_turnover", "sign_first", "level_turnover")]
from stage_level_turnover import level
from stage_luma8_map_turnover import successor
from stage_sign_first import change, sources as i16_sources


def digest(data):
    return sha256(data).hexdigest()


def controls():
    baseline = json.loads(BASE.read_bytes())["source_sha256"]
    owner = successor((AVC / "residual" / OWNER).read_text())
    unary = level((AVC / "residual" / LEVEL).read_text())
    i16 = i16_sources()[I16_CHAIN]
    if any(digest(body) != baseline[name] for name, body in
           ((OWNER, owner.encode()), (LEVEL, unary.encode()), (I16_CHAIN, i16))):
        raise ValueError("the generated LUMA8 residual control or I16 SIGN leaf differs from the sealed native deck")
    return owner, unary, i16.decode()


def luma8_chain(text):
    text = change(text, "module avc_cabac_i16_chain_level", "module avc_cabac_luma8_chain_level")
    text = change(text, "    parameter int TAG_BITS = 32,\n    parameter bit CATEGORY1_AC = 1'b0", "    parameter int TAG_BITS = 1")
    text = change(text, "    localparam logic [8:0] LEVEL_BASE = CATEGORY1_AC ? 9'd237 : 9'd227;",
                  "    localparam logic [8:0] LEVEL_BASE = 9'd426;")
    text = change(text, "    localparam logic [5:0] PREVIOUS_MAX = CATEGORY1_AC ? 6'd14 : 6'd15;",
                  "    localparam logic [5:0] PREVIOUS_MAX = 6'd7;")
    text = change(text, "// One nonzero progressive Intra_16x16 luma coefficient, DC or AC.",
                  "// Progressive LUMA8 coefficient with a prepared continuation in the same block.")
    text = change(text, "                                equal_one <= equal_one + 5'(magnitude_one);\n"
                        "                                greater_one <= greater_one + 5'(!magnitude_one);",
                  """                                // These are context classes, including in a full 64-level block.
                                if (equal_one < 5'd3) equal_one <= equal_one + 5'(magnitude_one);
                                if (greater_one < 5'd4) greater_one <= greater_one + 5'(!magnitude_one);""")
    return text


def luma8_owner(text):
    text = change(text, "    logic [2:0] equal_one, greater_one;", "    logic [6:0] remaining_levels;")
    text = change(text, "                             state != LEVEL_WAIT ? map_context : level_mode == 0 ? level_context + 9'd199 : 9'd0;",
                  "                             state != LEVEL_WAIT ? map_context : level_context;")
    text = change(text, """    // The shared level machine implements the same binarization at context base 227.
    // Only the saturated precursor counts 3 and 4 are visible to its contexts.
    avc_cabac_i16_dc_level #(.TAG_BITS(1)) coefficient (""",
                  """    // Build the residual credit during the map. SIGN can offer the
    // next FIRST without waiting for the populated mask's priority encoder.
    avc_cabac_luma8_chain_level #(.TAG_BITS(1)) coefficient (""")
    text = change(text, ".in_eq1({2'b0, equal_one}), .in_gt1({2'b0, greater_one}),",
                  ".in_eq1(5'd0), .in_gt1(5'd0), .next_valid(remaining_levels > 7'd1),")
    text = change(text, "                    equal_one <= 0;\n                    greater_one <= 0;",
                  "                    remaining_levels <= 0;")
    text = change(text, "                        block_significant[position] <= 1;",
                  "                        block_significant[position] <= 1;\n                        remaining_levels <= remaining_levels + 7'd1;")
    text = change(text, "                        block_significant[63] <= 1;",
                  "                        block_significant[63] <= 1;\n                        remaining_levels <= remaining_levels + 7'd1;")
    text = change(text, """                    if (level_value == 1 || level_value == -1) begin
                        if (equal_one < 3) equal_one <= equal_one + 3'd1;
                    end else if (greater_one < 4) begin
                        greater_one <= greater_one + 3'd1;
                    end
                    block_error <= level_error;
                    state <= level_error || pending_after_level == 0 ? EMIT : LEVEL_START;""",
                  """                    remaining_levels <= remaining_levels - 7'd1;
                    block_error <= level_error;
                    state <= level_error || remaining_levels == 7'd1 ? EMIT : LEVEL_WAIT;""")
    return text


def sources():
    owner, _, i16 = controls()
    return {OWNER: luma8_owner(owner).encode(), CHAIN: luma8_chain(i16).encode()}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    revised = sources()
    args.output.mkdir(mode=0o700)
    for filename, content in revised.items():
        (args.output / filename).write_bytes(content)
        print(filename, digest(content))
