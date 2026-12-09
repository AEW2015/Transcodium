#!/usr/bin/env python3
"""Preserve native chroma map ownership while chaining subsequent coefficient commands."""

from hashlib import sha256
from pathlib import Path


HERE = Path(__file__).resolve().parent
OWNER = "avc_cabac_chroma420_residual.sv"
OWNER_SHA = "2b357a3c5c560dea454ecbcf89657f893ac5f42fa24678880f8dec2087e7e9c1"
CHAIN = "avc_cabac_i16_chain_level.sv"
CONTROL_LEVEL = "avc_cabac_i16_dc_level.sv"


def change(source, old, new):
    if source.count(old) != 1:
        raise ValueError(f"expected one sealed chroma coefficient anchor for {old!r}")
    return source.replace(old, new)


def replacements(original):
    if sha256(original).hexdigest() != OWNER_SHA:
        raise ValueError("chroma turnover requires the sealed native chroma residual worker")
    source = original.decode()
    source = change(source, "    logic [4:0] equal_one, greater_one;", "    logic [3:0] remaining_levels;")
    source = change(source, "    avc_cabac_i16_dc_level #(.TAG_BITS(1)) coefficient (",
                    "    avc_cabac_i16_chain_level #(.TAG_BITS(1)) coefficient (")
    source = change(source, "        .in_eq1(equal_one), .in_gt1(greater_one),", """        // Chroma DC has four possible levels and AC has fifteen. The map
        // produces this credit before any level, independently of scan lookup.
        .in_eq1(5'd0), .in_gt1(5'd0), .next_valid(remaining_levels > 4'd1),""")
    source = change(source, "                    equal_one <= 0;\n                    greater_one <= 0;", "                    remaining_levels <= 0;")
    source = change(source, "                        block_significant[position] <= 1;",
                    "                        block_significant[position] <= 1;\n                        remaining_levels <= remaining_levels + 4'd1;")
    source = change(source, "                        block_significant <= inferred_mask;",
                    "                        block_significant <= inferred_mask;\n                        remaining_levels <= remaining_levels + 4'd1;")
    source = change(source, """                    if (level_value == 1 || level_value == -1)
                        equal_one <= equal_one + 5'd1;
                    else
                        greater_one <= greater_one + 5'd1;
                    block_error <= level_error;
                    state <= level_error || after_level == 0 ? EMIT : LEVEL_START;""", """                    remaining_levels <= remaining_levels - 4'd1;
                    block_error <= level_error;
                    state <= level_error || remaining_levels == 4'd1 ? EMIT : LEVEL_WAIT;""")
    return {OWNER: source.encode()}
