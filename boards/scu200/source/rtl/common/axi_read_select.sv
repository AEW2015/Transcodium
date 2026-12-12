// SPDX-License-Identifier: 0BSD
`timescale 1ns/1ps

// Two clients share one read burst. Ownership survives external AR stalls
// and stays fixed through RLAST. Drain discards the accepted response.
module axi_read_select (
    input logic clk, reset, drain,
    output logic idle,
    input logic [1:0] req_valid,
    output logic [1:0] req_ready,
    input logic [1:0][63:0] req_addr,
    input logic [1:0][7:0] req_len,
    input logic [1:0][2:0] req_size,
    output logic [1:0] rsp_valid,
    input logic [1:0] rsp_ready,

    output logic arvalid,
    input logic arready,
    output logic [63:0] araddr,
    output logic [7:0] arlen,
    output logic [2:0] arsize,
    input logic rvalid, rlast,
    output logic rready
);
    typedef enum logic [1:0] {CHOOSE, ADDRESS, DATA} state_t;
    state_t state;
    logic owner, preferred;
    wire selected = req_valid[preferred] ? preferred : !preferred;

    assign idle = state == CHOOSE;
    assign req_ready = !reset && !drain && idle && |req_valid ? 2'b01 << selected : 2'b00;
    assign arvalid = !reset && state == ADDRESS;
    assign rsp_valid = !reset && !drain && state == DATA && rvalid ? 2'b01 << owner : 2'b00;
    assign rready = !reset && state == DATA && (drain || rsp_ready[owner]);

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= CHOOSE;
            preferred <= 0;
        end else case (state)
            CHOOSE: if (|req_ready) begin
                owner <= selected;
                araddr <= req_addr[selected];
                arlen <= req_len[selected];
                arsize <= req_size[selected];
                state <= ADDRESS;
            end
            ADDRESS: if (arready) state <= DATA;
            DATA: if (rvalid && rready && rlast) begin
                preferred <= !owner;
                state <= CHOOSE;
            end
            default: state <= CHOOSE;
        endcase
    end
endmodule
