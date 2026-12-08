#!/usr/bin/env python3
"""Prototype running registered NV12 read addresses outside the fitted P4 project."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path


SCALAR_SOURCE = "codec-rtl/nv12_coding_unit_reader_window.sv"
PACKED_SOURCE = "codec-rtl/nv12_coding_unit_reader_window_avc4.sv"
ORIGINAL_SHA = {
    Path(SCALAR_SOURCE).name: "ef298beff020db7c7190d390dabab1c63a5a2e85868c2758aeb885b57afc4d87",
    Path(PACKED_SOURCE).name: "19b1304a95a3c3a53d180c77d724b6af44bd20eedb9f59ad4469679994581c63",
}


def replace(source, old, new):
    if source.count(old) != 1:
        raise ValueError(f"expected one source anchor: {old}")
    return source.replace(old, new)


def stage(original, output):
    if sha256(original.read_bytes()).hexdigest() != ORIGINAL_SHA.get(original.name):
        raise ValueError("expected the P4 1080p NV12 window reader from the routed image")
    source = original.read_text()
    source = replace(source, "    typedef enum logic [1:0] {IDLE, PREFETCH, EMIT, REPORT} state_t;",
                     """    // REGISTER_AR separates the plane/column sum from the downstream AR queue.
    typedef enum logic [2:0] {IDLE, REGISTER_AR, PREFETCH, EMIT, REPORT} state_t;""")
    source = replace(source, "    logic [63:0] y_address, uv_address;",
                     """    logic [63:0] y_band_address, uv_band_address, uv_column_address;
    logic [10:0] column_offset;""")
    source = replace(source, "    logic [10:0] y_row, uv_row, visible_row;\n", "")
    source = replace(source, "    logic second_unit, read_chroma, valid_window;",
                     "    logic second_unit, valid_window;")
    start = source.index("    assign read_chroma = ")
    stop = source.index("    assign emit_line = ", start)
    source = source[:start] + source[stop:]
    source = replace(source, "                    y_address <= luma_base;\n                    uv_address <= chroma_base;",
                     """                    y_band_address <= luma_base;
                    uv_band_address <= chroma_base;
                    column_offset <= 0;""")
    source = replace(source, "                        done_status <= 0;\n                        state <= PREFETCH;",
                     "                        done_status <= 0;\n                        state <= REGISTER_AR;")
    source = replace(source, "                PREFETCH: begin\n                    offered <= offered_next;",
                     """                REGISTER_AR: begin
                    araddr <= y_band_address + 64'(column_offset);
                    uv_column_address <= uv_band_address + 64'(column_offset);
                    state <= PREFETCH;
                end
                PREFETCH: begin
                    // Only advance on accepted AR. Reuse the final visible
                    // row for padded rows in the last coding-unit band.
                    if (issue) begin
                        if (offered == 15)
                            araddr <= uv_column_address;
                        else if (offered < 15 && (band != 67 || offered < 7))
                            araddr <= araddr + 64'(LUMA_PITCH);
                        else if (offered > 15 && offered < 23 && (band != 67 || offered < 19))
                            araddr <= araddr + 64'(CHROMA_PITCH);
                    end
                    offered <= offered_next;""")
    source = replace(source, """                                pair_column <= 0;
                                band <= band + 1'b1;
                            end else begin
                                pair_column <= pair_column + 1'b1;
                            end
                            state <= PREFETCH;""", """                                pair_column <= 0;
                                column_offset <= 0;
                                y_band_address <= y_band_address + 64'd16 * 64'(LUMA_PITCH);
                                uv_band_address <= uv_band_address + 64'd8 * 64'(CHROMA_PITCH);
                                band <= band + 1'b1;
                            end else begin
                                pair_column <= pair_column + 1'b1;
                                column_offset <= column_offset + 11'd32;
                            end
                            state <= REGISTER_AR;""")
    with output.open("x") as stream:
        stream.write(source)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("original", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    stage(args.original, args.output)
