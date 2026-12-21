#!/usr/bin/env python3
"""Opt in to separate native syntax metadata and pixel ownership on the exact VCL4 deck."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path


HERE = Path(__file__).resolve().parent
TOP = "sony_native_row_pixels_tb.sv"
ENTROPY = "avc_i_row_cross_entropy.sv"
TOP_SHA = "7a0a7d15df10e6e6cf6fb879c5df6022778b0dec522ab5bddf041ea919bc609e"
ENTROPY_SHA = "8803254a8cfaff2b487048f26a3a67adf37e5cdd38486243c4a390b48fbf7af4"
LEAVES = ("avc_uhd_syntax_row_ledger.sv", "avc_uhd_header_lookahead_join.sv", "au0_header_lookahead_monitor.sv")


def change(source, old, new):
    if source.count(old) != 1:
        raise ValueError(f"expected one sealed native header anchor for {old!r}")
    return source.replace(old, new)


def entropy_source(original):
    if sha256(original).hexdigest() != ENTROPY_SHA:
        raise ValueError("native header lookahead requires the exact chroma-elastic entropy source")
    text = change(original.decode(), "    input logic clk, rst,\n    input logic neighbor_valid,",
                  "    input logic clk, rst,\n    input logic abort_lookahead,\n    input logic neighbor_valid,")
    text = change(text, "(slice_error || (source_exhausted && window_wait) || (rom_valid && !context_valid)))",
                  "(abort_lookahead || slice_error || (source_exhausted && window_wait) || (rom_valid && !context_valid)))")
    return text.encode()


def row_source(original, enabled):
    if sha256(original).hexdigest() != TOP_SHA:
        raise ValueError("native header lookahead requires the exact chroma-elastic row top")
    value = int(enabled)
    text = change(original.decode(), "module sony_native_row_pixels_tb (",
                  f"module sony_native_row_pixels_tb #(parameter bit ENABLE_HEADER_LOOKAHEAD = 1'b{value}) (")
    text = change(text, "    assign header_ready = recon_header_ready && chroma_empty;", """    logic next_header_ready, next_header_valid, abort_lookahead;
    logic pixel_request_valid, pixel_request_ready, pixel_response_valid, pixel_response_ready, pixel_top_available;
    logic [15:0] pixel_response_address;
    logic [34:0] pixel_top_metadata;
    logic lookahead_claim, lookahead_pixel_granted, lookahead_pending, lookahead_prior_pixel_pending;
    assign header_ready = ENABLE_HEADER_LOOKAHEAD ? next_header_ready && !abort_lookahead : recon_header_ready && chroma_empty;

    if (ENABLE_HEADER_LOOKAHEAD) begin : separate_header
        logic [7:0] slice_epoch;
        logic [15:0] pixel_cursor;
        logic syntax_active, syntax_query_ready, syntax_valid, syntax_commit_ready, syntax_fault;
        logic syntax_top_available, join_fault, slice_fault;
        logic join_pixel_request_valid, join_pixel_response_ready;
        logic [34:0] syntax_top_metadata;
        logic [7:0] syntax_response_epoch;
        logic [15:0] syntax_response_address;
        wire new_slice = event_valid && event_ready;
        wire bad_reconstruction = pixels_valid && pixels_error;
        wire bad_termination = mb_terminate_valid && (!syntax_active || !syntax_commit_ready);
        wire bad_syntax_response = syntax_valid && neighbor_ready &&
                                   (syntax_response_epoch != slice_epoch || syntax_response_address != header_address);
        wire failed = syntax_fault || join_fault || bad_termination || bad_syntax_response || bad_reconstruction;
        assign abort_lookahead = slice_fault || failed;
        assign lookahead_claim = neighbor_ready && syntax_query_ready && !abort_lookahead;
        assign lookahead_prior_pixel_pending = pixel_cursor != pixel_response_address;
        assign pixel_request_valid = join_pixel_request_valid && !abort_lookahead;
        assign pixel_response_ready = join_pixel_response_ready && !abort_lookahead;
        assign neighbor_valid = syntax_valid && !abort_lookahead;
        assign neighbor_top_available = syntax_top_available;
        assign neighbor_top_metadata = syntax_top_metadata;

        always_ff @(posedge clk) begin
            if (rst) begin
                slice_epoch <= 0;
                slice_fault <= 0;
                pixel_cursor <= 0;
            end else if (new_slice) begin
                slice_epoch <= slice_epoch + 1'b1;
                slice_fault <= 0;
                pixel_cursor <= first_mb;
            end else begin
                if (failed) slice_fault <= 1;
                if (pending && retire_ready) pixel_cursor <= pixel_cursor + 1'b1;
            end
        end

        // The commit precedes the pixel table update and carries the last
        // accepted coefficient flags of the same entropy owner.
        avc_uhd_syntax_row_ledger syntax_rows (
            .clk, .rst, .abort_slice(slice_fault || bad_reconstruction),
            .slice_start(new_slice), .slice_epoch(slice_epoch + 8'd1), .first_mb,
            .query_valid(neighbor_ready && !abort_lookahead), .query_ready(syntax_query_ready),
            .query_epoch(slice_epoch), .query_mb(header_address),
            .response_valid(syntax_valid), .response_ready(neighbor_ready && !abort_lookahead),
            .response_epoch(syntax_response_epoch), .response_mb(syntax_response_address),
            .top_available(syntax_top_available), .top_metadata(syntax_top_metadata),
            .commit_valid(mb_terminate_valid && !abort_lookahead), .commit_ready(syntax_commit_ready), .commit_epoch(slice_epoch),
            .commit_mb(header_address), .commit_metadata(bottom_metadata), .commit_last(mb_terminate_end),
            .active(syntax_active), .protocol_fault(syntax_fault)
        );

        avc_uhd_header_lookahead_join header_join (
            .clk, .flush(rst || new_slice || slice_fault || bad_reconstruction), .epoch(slice_epoch),
            .syntax_claim(lookahead_claim), .syntax_address(header_address), .pixel_cursor,
            .pixel_request_valid(join_pixel_request_valid), .pixel_request_ready(pixel_request_ready && !abort_lookahead),
            .pixel_response_valid(pixel_response_valid && !abort_lookahead), .pixel_response_ready(join_pixel_response_ready),
            .header_valid, .header_address, .old_queue_empty(chroma_empty), .reconstruction_ready(recon_header_ready),
            .header_ready(next_header_ready), .reconstruction_header_valid(next_header_valid),
            .claim_pending(lookahead_pending), .pixel_granted(lookahead_pixel_granted),
            .claimed_address(pixel_response_address), .protocol_fault(join_fault)
        );
    end else begin : combined_header
        assign abort_lookahead = 0;
        assign next_header_ready = 0;
        assign next_header_valid = 0;
        assign lookahead_claim = 0;
        assign lookahead_pending = 0;
        assign lookahead_pixel_granted = 0;
        assign lookahead_prior_pixel_pending = 0;
        assign pixel_request_valid = neighbor_ready;
        assign pixel_response_ready = neighbor_ready;
        assign pixel_response_address = header_address;
        assign neighbor_valid = pixel_response_valid;
        assign neighbor_top_available = pixel_top_available;
        assign neighbor_top_metadata = pixel_top_metadata;
    end""")
    text = change(text, "assign queue_flush = rst || (event_valid && event_ready) || (entropy_done && entropy_error);",
                  "assign queue_flush = rst || (event_valid && event_ready) || (entropy_done && entropy_error) || abort_lookahead;")
    text = change(text, ".request_valid(neighbor_ready), .request_ready(), .column(),\n"
                  "        .response_valid(neighbor_valid), .response_ready(neighbor_ready),\n"
                  "        .top_available(neighbor_top_available), .top_right_available(neighbor_top_right_available), .top_left_available(neighbor_top_left_available),\n"
                  "        .top_metadata(neighbor_top_metadata), .top_right_metadata(), .top_pixels(neighbor_top_pixels),",
                  ".request_valid(pixel_request_valid), .request_ready(pixel_request_ready), .column(),\n"
                  "        .response_valid(pixel_response_valid), .response_ready(pixel_response_ready),\n"
                  "        .top_available(pixel_top_available), .top_right_available(neighbor_top_right_available), .top_left_available(neighbor_top_left_available),\n"
                  "        .top_metadata(pixel_top_metadata), .top_right_metadata(), .top_pixels(neighbor_top_pixels),")
    text = change(text, "            if (neighbor_valid && neighbor_ready) begin\n"
                  "                saved_pixel_top <= neighbor_top_pixels;\n"
                  "                saved_pixel_top_available <= neighbor_top_available;",
                  "            if (pixel_response_valid && pixel_response_ready) begin\n"
                  "                saved_pixel_top <= neighbor_top_pixels;\n"
                  "                saved_pixel_top_available <= pixel_top_available;")
    text = change(text, "        .clk, .rst, .neighbor_valid, .neighbor_ready, .neighbor_top_available, .neighbor_top_metadata,",
                  "        .clk, .rst, .abort_lookahead, .neighbor_valid, .neighbor_ready, .neighbor_top_available, .neighbor_top_metadata,")
    text = change(text, "        .header_valid(header_valid && chroma_empty), .header_ready(recon_header_ready),",
                  "        .header_valid(ENABLE_HEADER_LOOKAHEAD ? next_header_valid && !abort_lookahead : header_valid && chroma_empty),\n"
                  "        .header_ready(recon_header_ready),")
    text = change(text, "if (!rst && neighbor_valid && neighbor_ready) begin\n"
                  "            if (neighbor_top_available != (header_address >= first_mb + 16'd240) ||\n"
                  "                neighbor_top_right_available != (header_address >= first_mb + 16'd240 && (header_address % 16'd240 != 16'd239)) ||\n"
                  "                neighbor_top_left_available != (header_address >= first_mb + 16'd240 && (header_address % 16'd240 != 0)))\n"
                  "                $fatal(1, \"same-slice neighbor availability differed at original MB %0d\", header_address);",
                  "if (!rst && pixel_response_valid && pixel_response_ready) begin\n"
                  "            if (pixel_top_available != (pixel_response_address >= first_mb + 16'd240) ||\n"
                  "                neighbor_top_right_available != (pixel_response_address >= first_mb + 16'd240 && (pixel_response_address % 16'd240 != 16'd239)) ||\n"
                  "                neighbor_top_left_available != (pixel_response_address >= first_mb + 16'd240 && (pixel_response_address % 16'd240 != 0)))\n"
                  "                $fatal(1, \"same-slice neighbor availability differed at original MB %0d\", pixel_response_address);")
    text = change(text, "unavailable same-slice neighbor supplied stale data at MB %0d\", header_address);",
                  "unavailable same-slice neighbor supplied stale data at MB %0d\", pixel_response_address);")
    return text.encode()


def overlay(top, entropy, enabled=True):
    return {TOP: row_source(top, enabled), ENTROPY: entropy_source(entropy),
            **{name: (HERE / name).read_bytes() for name in LEAVES}}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("row_top", type=Path)
    parser.add_argument("entropy", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--disabled", action="store_true")
    args = parser.parse_args()
    files = overlay(args.row_top.read_bytes(), args.entropy.read_bytes(), enabled=not args.disabled)
    args.output.mkdir(mode=0o700)
    for name, body in files.items():
        (args.output / name).write_bytes(body)
        print(name, sha256(body).hexdigest())
