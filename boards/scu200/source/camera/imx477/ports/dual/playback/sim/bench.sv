`timescale 1ns/1ps
// Simulation-only first-word fall-through queue. Count actual outstanding
// Y0/Cb/Y1/Cr words, retaining SOF and EOL. Ignore vendor reset pipelines.
module xpm_fifo_sync #(
    parameter FIFO_MEMORY_TYPE = "block", FIFO_WRITE_DEPTH = 1024,
              WRITE_DATA_WIDTH = 34, READ_DATA_WIDTH = 34, READ_MODE = "fwft",
              FIFO_READ_LATENCY = 0, USE_ADV_FEATURES = "0000"
) (
    input wire wr_clk, rst, wr_en, rd_en, sleep, injectsbiterr, injectdbiterr,
    input wire [33:0] din,
    output wire full, wr_rst_busy, rd_rst_busy, empty,
    output wire [33:0] dout
);
`ifdef TEST_DEPTH
    localparam int DEPTH = `TEST_DEPTH;
`else
    localparam int DEPTH = FIFO_WRITE_DEPTH;
`endif
    localparam int A = $clog2(DEPTH);
    logic [33:0] memory [0:DEPTH-1];
    logic [A-1:0] wr, rd;
    logic [A:0] count;
    assign full = count[A];
    assign empty = count == 0;
    assign wr_rst_busy = 0;
    assign rd_rst_busy = 0;
    assign dout = memory[rd];
    initial begin
        if (READ_MODE != "fwft" || FIFO_READ_LATENCY != 0 ||
            WRITE_DATA_WIDTH != 34 || READ_DATA_WIDTH != 34 || DEPTH != (1<<A))
            $fatal(1,"Unsupported camera FIFO configuration");
    end
    always_ff @(posedge wr_clk) begin
        if (rst) begin
            count <= 0;
            wr <= 0;
            rd <= 0;
        end else begin
            if ((full && wr_en) || (empty && rd_en)) $fatal(1,"Illegal FIFO access");
            if (wr_en) begin
                memory[wr] <= din;
                wr <= wr + 1'b1;
            end
            if (rd_en) rd <= rd + 1'b1;
            count <= count + (A+1)'(wr_en) - (A+1)'(rd_en);
        end
    end
endmodule

module bench (
    input logic clk, reset, calibrated, request_valid, request_last, byte_ready, skip_idle,
    input logic [8:0] frame_count,
    output wire request_ready, fault, underflow, protocol_fault, missed_deadline,
    output wire [7:0] slot,
    output wire arvalid, input logic arready, output wire [63:0] araddr,
    output wire [7:0] arlen, output wire [2:0] arsize, output wire [1:0] arburst,
    output wire rready, input logic rvalid, rlast,
    input logic [1:0] rresp, input logic [255:0] rdata,
    output wire byte_valid, byte_last, byte_key, output wire [67:0] byte_data,
    output wire [31:0] count,
    output wire stall_av1, stall_av2, accept_raw, accept1, accept2,
    output wire word_valid, word_ready, word_sof, word_eol, output wire [31:0] word_data
);
    cam8_ddr dut (.*);
    assign count = 32'(dut.input_words.count);
    assign stall_av1 = dut.pixel_valid && !dut.pair.ready1;
    assign stall_av2 = dut.pixel_valid && !dut.pair.ready2;
    assign accept_raw = dut.pair.accept_raw;
    assign accept1 = dut.pair.valid1 && dut.pair.room1;
    assign accept2 = dut.pair.valid2 && dut.pair.room2;
    assign word_valid = dut.word_valid;
    assign word_ready = dut.word_ready;
    assign word_sof = dut.word_sof;
    assign word_eol = dut.word_eol;
    assign word_data = dut.word_data;
endmodule
