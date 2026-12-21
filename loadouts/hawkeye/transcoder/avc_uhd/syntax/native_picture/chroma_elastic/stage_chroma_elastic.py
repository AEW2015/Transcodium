#!/usr/bin/env python3
"""Insert the chroma-only coefficient queue in the exact native VCL4 model."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path


HERE = Path(__file__).resolve().parent
TOP = "sony_native_row_pixels_tb.sv"
TOP_SHA = "d4e94e18649b4a54b0a6c7ea4af47025c6430326be1ca29afe90ecf4aa62c56c"
MONITOR = "au0_no_offer_monitor.sv"
QUEUE = HERE / "avc_uhd_chroma_block_queue.sv"
CHECKS = HERE / "au0_chroma_elastic_checks.sv"


def change(source, old, new):
    if source.count(old) != 1:
        raise ValueError(f"expected one pinned native chroma queue anchor for {old!r}")
    return source.replace(old, new)


def overlay(top):
    if sha256(top).hexdigest() != TOP_SHA:
        raise ValueError("native chroma queue requires the exact row reconstruction top")
    source = top.decode()
    source = change(source, "    logic block_coded;", """    logic block_coded;
    logic entropy_coefficient_credit, recon_header_ready;
    logic queue_flush, chroma_empty, input_chroma, use_chroma, chroma_in_valid, chroma_in_ready, chroma_out_valid;
    logic chroma_out_ready, allow_fault, owner_valid, owner_i8, owner_match;
    logic [15:0] owner_address, queued_address;
    logic queued_i8, queued_last, queued_error, reconstruct_block_valid, reconstruct_block_last, reconstruct_block_error;
    logic [4:0] queued_index, reconstruct_block_index;
    logic [255:0] queued_levels;
    logic [1023:0] reconstruct_block_levels;
    logic [1:0] chroma_occupancy;

    assign queue_flush = rst || (event_valid && event_ready) || (entropy_done && entropy_error);
    assign chroma_empty = chroma_occupancy == 0;
    assign header_ready = recon_header_ready && chroma_empty;
    assign input_chroma = block_index >= (owner_i8 ? 5'd4 : 5'd17);
    assign use_chroma = !chroma_empty || (block_valid && input_chroma);
    // A failed tail waits for preceding blocks and reaches reconstruction
    // on its own acceptance edge, preserving the original error aperture.
    assign allow_fault = !block_error || (chroma_empty && block_ready);
    assign entropy_coefficient_credit = owner_valid && (input_chroma ? chroma_in_ready && allow_fault : chroma_empty && block_ready);
    assign chroma_in_valid = block_valid && input_chroma && owner_valid && allow_fault && accept_coefficients;
    assign owner_match = owner_valid && queued_address == owner_address && queued_i8 == owner_i8;
    assign chroma_out_ready = block_ready && accept_coefficients && owner_match;
    assign reconstruct_block_valid = accept_coefficients && (use_chroma ? chroma_out_valid && owner_match : block_valid);
    assign reconstruct_block_index = use_chroma ? queued_index : block_index;
    assign reconstruct_block_levels = use_chroma ? {768'd0, queued_levels} : block_levels;
    assign reconstruct_block_last = use_chroma ? queued_last : block_last;
    assign reconstruct_block_error = use_chroma ? queued_error : block_error;

    avc_uhd_chroma_block_queue chroma_queue (
        .clk, .flush(queue_flush), .in_valid(chroma_in_valid), .in_ready(chroma_in_ready),
        .in_data({owner_address, owner_i8, block_index, block_last, block_error, block_levels[255:0]}),
        .out_valid(chroma_out_valid), .out_ready(chroma_out_ready),
        .out_data({queued_address, queued_i8, queued_index, queued_last, queued_error, queued_levels}),
        .occupancy(chroma_occupancy)
    );

    always_ff @(posedge clk) begin
        if (queue_flush) owner_valid <= 0;
        else if (header_valid && header_ready) begin
            owner_valid <= 1;
            owner_address <= header_address;
            owner_i8 <= header_transform_8x8;
        end else if (pixels_valid && pixels_ready && pixels_last) owner_valid <= 0;
        if (!queue_flush && chroma_out_valid && !owner_match)
            $fatal(1, "queued chroma block belongs to a stale reconstruction owner");
    end""")
    source = change(source, "if (block_valid && block_ready && accept_coefficients) begin",
                    "if (block_valid && entropy_coefficient_credit && accept_coefficients) begin")
    source = change(source, "assign done_valid = entropy_done && recon_idle;",
                    "assign done_valid = entropy_done && recon_idle && chroma_empty;")
    source = change(source, ".block_valid, .block_ready(block_ready && accept_coefficients), .block_index, .block_coded,",
                    ".block_valid, .block_ready(entropy_coefficient_credit && accept_coefficients), .block_index, .block_coded,")
    source = change(source, ".done_ready(done_ready && recon_idle), .end_of_slice, .done_error(entropy_error),",
                    ".done_ready(done_ready && recon_idle && chroma_empty), .end_of_slice, .done_error(entropy_error),")
    source = change(source, ".header_valid, .header_ready, .header_address, .header_transform_8x8, .header_i16_mode,",
                    ".header_valid(header_valid && chroma_empty), .header_ready(recon_header_ready),\n"
                    "        .header_address, .header_transform_8x8, .header_i16_mode,")
    return change(source, """.i8_weights, .block_valid(block_valid && accept_coefficients), .block_ready, .block_index,
        .block_error, .block_last, .block_levels, .pixels_valid, .pixels_ready, .pixels_address, .pixels_plane,""",
                  """.i8_weights, .block_valid(reconstruct_block_valid), .block_ready, .block_index(reconstruct_block_index),
        .block_error(reconstruct_block_error), .block_last(reconstruct_block_last), .block_levels(reconstruct_block_levels),
        .pixels_valid, .pixels_ready, .pixels_address, .pixels_plane,""").encode()


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("top", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    sources = {TOP: overlay(args.top.read_bytes()), QUEUE.name: QUEUE.read_bytes()}
    args.output.mkdir(mode=0o700)
    for name, body in sources.items():
        (args.output / name).write_bytes(body)
        print(name, sha256(body).hexdigest())


if __name__ == "__main__":
    main()
