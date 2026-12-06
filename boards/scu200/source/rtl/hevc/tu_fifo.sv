`timescale 1ns/1ps

// Single-clock token queue with a registered RAM read. The producer reserves
// one entry for each unbackpressured end-of-coefficients event.
module hevc_natural_tu_fifo #(
    parameter int DEPTH = 256,
    parameter int WIDTH = 44,
    localparam int ADDRESS_BITS = $clog2(DEPTH)
) (
    input logic clk, reset,
    input logic push,
    input logic [WIDTH-1:0] push_data,
    output logic room_for_token,
    output logic next_valid,
    input logic next_ready,
    output logic [WIDTH-1:0] next_data
);
    (* ram_style = "block" *) logic [WIDTH-1:0] memory [0:DEPTH-1];
    logic [ADDRESS_BITS-1:0] read_pointer, write_pointer;
    logic [ADDRESS_BITS:0] stored;
    wire pop_ram = stored != 0 && (!next_valid || next_ready);
    assign room_for_token = stored < (ADDRESS_BITS+1)'(DEPTH-1);

    always_ff @(posedge clk) begin
        if (push && !reset) memory[write_pointer] <= push_data;
        if (pop_ram) next_data <= memory[read_pointer];
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            read_pointer <= 0;
            write_pointer <= 0;
            next_valid <= 0;
            stored <= 0;
        end else begin
            if (push) write_pointer <= write_pointer+1'b1;
            if (pop_ram) read_pointer <= read_pointer+1'b1;
            if (!next_valid || next_ready) next_valid <= pop_ram;
            case ({push,pop_ram})
                2'b01: stored <= stored-1'b1;
                2'b10: stored <= stored+1'b1;
                default: ;
            endcase
        end
    end
endmodule
