#!/usr/bin/env python3
"""Permit the next I420 macroblock band to fill while the previous band drains."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
BASE = HERE.parent / "avc_uhd_i420_store.sv"
BASE_SHA = "4a37017ebbaad4ec094b90540fa520bc84b23031a7a9d6b83d9f84e865a13e66"
CONTROL = HERE / "sony-au0-parallel-retimed-native.json"
CONTROL_SHA = "434498bca5dcd9a14c137dc7a2b2a63af7bbb140d7072a09116f5735ff831b7e"

STORE = """    // Each band owns eight single-write RAM lanes. Publication separates
    // the bank being filled from the bank supplying the pending AXI pair.
    for (genvar slot = 0; slot < 2; ++slot) begin : bands
        for (genvar bank = 0; bank < 8; ++bank) begin : lanes
            (* ramstyle = "M20K, no_rw_check" *) logic [31:0] words [0:BAND_LINES-1];
            wire first = lane == 3'(bank);
            wire second = luma && lane + 3'd1 == 3'(bank);
            always_ff @(posedge clk) begin
                if (saved_valid && !done_error && fill_bank == 1'(slot) && (first || second))
                    words[fill_line] <= first ? row_pixels[31:0] : row_pixels[63:32];
                if (read_offer && drain_bank == 1'(slot))
                    read_data[slot][32 * bank +: 32] <= words[flush_line];
            end
        end
    end

    assert property (@(posedge clk) disable iff (reset)
        saved_valid && read_offer |-> fill_bank != drain_bank);

"""

ACTIVE = """                        state <= ACTIVE;
                    end
                end
                ACTIVE: begin
                    if (done_error || write_fault || bad_chunk) begin
                        saved_valid <= 0;
                        if (!sending && pending_b == 0) state <= REPORT;
                    end else begin
                        if (chunk_valid && chunk_ready) begin
                            saved_valid <= 1;
                            saved_chunk <= chunk_index;
                            saved_pixels <= chunk_pixels;
                            chunk_row <= 0;
                        end
                        if (saved_valid) begin
                            if (!end_row) chunk_row <= chunk_row + 1'b1;
                            else begin
                                saved_valid <= 0;
                                if (expected_chunk != 11) expected_chunk <= expected_chunk + 1'b1;
                                else begin
                                    expected_chunk <= 0;
                                    if (mb_col != column_t'(MB_COLUMNS - 1)) mb_col <= mb_col + 1'b1;
                                    else mb_col <= 0;
                                end
                            end
                        end
                        if (band_filled) begin
                            full_banks[fill_bank] <= 1;
                            fill_bank <= !fill_bank;
                            if (fill_row == row_t'(MB_ROW_COUNT - 1)) all_filled <= 1;
                            else fill_row <= fill_row + 1'b1;
                        end
                        if (band_drained) begin
                            full_banks[drain_bank] <= 0;
                            if (drain_row == row_t'(MB_ROW_COUNT - 1)) state <= REPORT;
                            else begin
                                drain_row <= drain_row + 1'b1;
                                drain_bank <= !drain_bank;
                                {flush_line, all_offered} <= '0;
                                y_base <= y_base + 33'(16 * WIDTH);
                                cb_base <= cb_base + 33'(4 * WIDTH);
                                cr_base <= cr_base + 33'(4 * WIDTH);
                            end
                        end
                    end
                end
"""


def replace(source, before, after):
    if source.count(before) != 1:
        raise ValueError(f"expected one store source match for {before!r}")
    return source.replace(before, after)


def candidate(original):
    if sha256(original).hexdigest() != BASE_SHA:
        raise ValueError("expected the stock single-band I420 writer")
    source = original.decode()
    source = replace(source, "{IDLE, COLLECT, WRITE_BAND, REPORT}", "{IDLE, ACTIVE, REPORT}")
    source = replace(source, "    row_t band_row;", """    row_t fill_row, drain_row;
    logic fill_bank, drain_bank, all_filled;
    logic [1:0] full_banks;
    logic [255:0] read_data [2];
    logic band_filled, band_drained, bad_chunk;""")
    source = replace(source, "    assign chunk_ready = !reset && state == COLLECT && !saved_valid;", """    assign chunk_ready = !reset && state == ACTIVE && !done_error && !all_filled &&
                         !saved_valid && (!full_banks[fill_bank] || chunk_error);
    assign bad_chunk = chunk_valid && chunk_ready &&
                       (chunk_error || chunk_index != expected_chunk || chunk_last != (expected_chunk == 11));
    assign band_filled = state == ACTIVE && saved_valid && end_row && expected_chunk == 11 &&
                         mb_col == column_t'(MB_COLUMNS - 1);
    assign band_drained = state == ACTIVE && full_banks[drain_bank] && !sending &&
                          pending_b == 0 && all_offered;
    assign wdata = read_data[drain_bank];""")
    source = replace(source, "    assign read_offer = state == WRITE_BAND && !all_offered && !done_error && !write_fault &&",
                     """    assign read_offer = state == ACTIVE && full_banks[drain_bank] &&
                        !all_offered && !done_error && !write_fault && !bad_chunk &&""")
    source = replace(source, """            saved_valid <= 0;
            done_error <= 0;""", """            saved_valid <= 0;
            full_banks <= 0;
            done_error <= 0;""")
    source = replace(source, "            if (write_fault) done_error <= 1;",
                     "            if (write_fault || bad_chunk) done_error <= 1;")
    source = replace(source, "                    {band_row, mb_col, expected_chunk} <= '0;", """                    {fill_row, drain_row, mb_col, expected_chunk} <= '0;
                    {fill_bank, drain_bank, all_filled, full_banks} <= '0;
                    {flush_line, all_offered} <= '0;""")
    start = source.index("    // Each 32-bit RAM lane")
    finish = source.index("    always_ff @(posedge clk) begin\n        if (reset) begin", start)
    source = source[:start] + STORE + source[finish:]
    start = source.index("                        state <= COLLECT;")
    finish = source.index("                REPORT: if (done_ready)", start)
    return (source[:start] + ACTIVE + source[finish:]).encode()


def stage(output):
    if sha256(CONTROL.read_bytes()).hexdigest() != CONTROL_SHA:
        raise ValueError("parallel writer proof no longer matches the source overlay")
    data = candidate(BASE.read_bytes())
    output.mkdir(mode=0o700)
    (output / BASE.name).write_bytes(data)
    receipt = {"scope": "Two-band I420 writer source overlay", "physical_hardware": False,
               "control_sha256": BASE_SHA, "parallel_control_receipt_sha256": CONTROL_SHA,
               "candidate_sha256": sha256(data).hexdigest(), "directed_replay_verified": False}
    (output / "source.json").write_text(json.dumps(receipt, indent=2) + "\n")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    stage(parser.parse_args().output.resolve())
