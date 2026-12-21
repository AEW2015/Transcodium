`timescale 1ns/1ps

// Simulation model for one XGMII receiver and a store-and-forward frame FIFO.
// XGMII has no ready signal. A validated frame commits atomically at /T/
// or counts as one whole-frame overflow. The output retains the FCS bytes.
module sfp_xgmii_rx_model #(
    parameter int FRAME_BYTES = 1518,
    parameter int FIFO_DEPTH = 4
) (
    input logic clk,
    input logic reset,
    input logic [63:0] rx_data,
    input logic [7:0] rx_ctrl,
    input logic out_ready,
    output logic out_valid,
    output int out_length,
    output logic [FRAME_BYTES*8-1:0] out_data,
    output int high_water,
    output int fcs_errors,
    output int framing_errors,
    output int overflow_drops,
    output int starts_lane0,
    output int starts_lane4
);
    localparam logic [7:0] START = 8'hfb, TERMINATE = 8'hfd, IDLE = 8'h07;
    localparam logic [31:0] ETH_CRC_RESIDUE = 32'hdebb20e3;

    logic [FRAME_BYTES*8-1:0] fifo_data [FIFO_DEPTH];
    int fifo_length [FIFO_DEPTH];
    int read_index, write_index, queued;

    logic collecting;
    logic malformed;
    int preamble_bytes;
    int frame_length;
    logic [31:0] crc;
    logic [FRAME_BYTES*8-1:0] frame_data;

    assign out_valid = queued > 0;
    assign out_length = fifo_length[read_index];
    assign out_data = fifo_data[read_index];

    function automatic logic [31:0] crc_after_byte(input logic [31:0] before_byte,
                                                   input logic [7:0] value);
        logic [31:0] next_crc;
        next_crc = before_byte ^ {24'b0, value};
        for (int i = 0; i < 8; ++i)
            next_crc = (next_crc >> 1) ^ (next_crc[0] ? 32'hedb88320 : 32'b0);
        return next_crc;
    endfunction

    always @(posedge clk) begin : receive_word
        int next_queued;
        logic [7:0] value;

        if (reset) begin
            read_index <= 0;
            write_index <= 0;
            queued <= 0;
            collecting = 0;
            malformed = 0;
            preamble_bytes = 0;
            frame_length = 0;
            crc = '1;
            frame_data = '0;
            high_water <= 0;
            fcs_errors <= 0;
            framing_errors <= 0;
            overflow_drops <= 0;
            starts_lane0 <= 0;
            starts_lane4 <= 0;
        end else begin
            next_queued = queued;
            if (out_valid && out_ready) begin
                next_queued--;
                read_index <= (read_index + 1) % FIFO_DEPTH;
            end
            for (int lane = 0; lane < 8; ++lane) begin
                value = rx_data[8*lane +: 8];
                if (!collecting) begin
                    if (rx_ctrl[lane] && value == START && (lane == 0 || lane == 4)) begin
                        collecting = 1;
                        malformed = 0;
                        preamble_bytes = 0;
                        frame_length = 0;
                        crc = '1;
                        frame_data = '0;
                        if (lane == 0)
                            starts_lane0 <= starts_lane0 + 1;
                        else
                            starts_lane4 <= starts_lane4 + 1;
                    end else if (!rx_ctrl[lane] || value != IDLE)
                        framing_errors <= framing_errors + 1;
                end else if (rx_ctrl[lane]) begin
                    if (value == TERMINATE) begin
                        collecting = 0;
                        if (malformed || preamble_bytes != 7 || frame_length < 64)
                            framing_errors <= framing_errors + 1;
                        else if (crc != ETH_CRC_RESIDUE)
                            fcs_errors <= fcs_errors + 1;
                        else if (next_queued == FIFO_DEPTH)
                            overflow_drops <= overflow_drops + 1;
                        else begin
                            fifo_data[write_index] <= frame_data;
                            fifo_length[write_index] <= frame_length;
                            write_index <= (write_index + 1) % FIFO_DEPTH;
                            next_queued++;
                        end
                    end else
                        malformed = 1;
                end else if (preamble_bytes < 7) begin
                    if (value != (preamble_bytes == 6 ? 8'hd5 : 8'h55))
                        malformed = 1;
                    preamble_bytes++;
                end else if (frame_length < FRAME_BYTES) begin
                    frame_data[8*frame_length +: 8] = value;
                    frame_length++;
                    crc = crc_after_byte(crc, value);
                end else
                    malformed = 1;
            end
            queued <= next_queued;
            if (next_queued > high_water)
                high_water <= next_queued;
        end
    end
endmodule
