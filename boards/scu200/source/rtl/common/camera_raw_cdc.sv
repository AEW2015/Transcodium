`timescale 1ns/1ps

// Source descriptors cross after the source DDR write fence. Release
// events cross after the host write fence. The codec bridge provides the
// shared reset epoch and blocks DMA and camera admission until recovery.
module camera_raw_cdc (
    input logic pcie_clk, pcie_online, codec_clk, codec_reset,
    input logic codec_raw_desc_valid, codec_raw_desc_slot,
    output logic codec_raw_desc_ready,
    input logic [63:0] codec_raw_desc_base, codec_raw_desc_frame_id,
    output logic pcie_raw_desc_valid, pcie_raw_desc_slot,
    input logic pcie_raw_desc_ready,
    output logic [63:0] pcie_raw_desc_base, pcie_raw_desc_frame_id,
    input logic pcie_raw_release_valid, pcie_raw_release_slot, pcie_raw_release_good,
    input logic [63:0] pcie_raw_release_frame_id,
    output logic pcie_raw_release_ready,
    output logic codec_raw_release_valid, codec_raw_release_slot, codec_raw_release_good,
    output logic [63:0] codec_raw_release_frame_id,
    input logic codec_raw_release_ready
);
    logic desc_full, desc_wr_busy, desc_empty, desc_rd_busy;
    logic release_full, release_wr_busy, release_empty, release_rd_busy;
    assign codec_raw_desc_ready = !codec_reset && !desc_wr_busy && !desc_full;
    assign pcie_raw_desc_valid = pcie_online && !desc_rd_busy && !desc_empty;
    assign pcie_raw_release_ready = pcie_online && !release_wr_busy && !release_full;
    assign codec_raw_release_valid = !codec_reset && !release_rd_busy && !release_empty;

    codec_stream_async #(.WIDTH(129)) descriptors (
        .wr_clk(codec_clk), .wr_reset(codec_reset),
        .wr_enable(codec_raw_desc_valid && codec_raw_desc_ready),
        .wr_data({codec_raw_desc_slot, codec_raw_desc_base, codec_raw_desc_frame_id}),
        .full(desc_full), .wr_busy(desc_wr_busy),
        .rd_clk(pcie_clk), .rd_enable(pcie_raw_desc_valid && pcie_raw_desc_ready),
        .rd_data({pcie_raw_desc_slot, pcie_raw_desc_base, pcie_raw_desc_frame_id}),
        .empty(desc_empty), .rd_busy(desc_rd_busy)
    );
    codec_stream_async #(.WIDTH(66)) releases (
        .wr_clk(pcie_clk), .wr_reset(!pcie_online),
        .wr_enable(pcie_raw_release_valid && pcie_raw_release_ready),
        .wr_data({pcie_raw_release_slot, pcie_raw_release_good, pcie_raw_release_frame_id}),
        .full(release_full), .wr_busy(release_wr_busy),
        .rd_clk(codec_clk), .rd_enable(codec_raw_release_valid && codec_raw_release_ready),
        .rd_data({codec_raw_release_slot, codec_raw_release_good, codec_raw_release_frame_id}),
        .empty(release_empty), .rd_busy(release_rd_busy)
    );
endmodule
