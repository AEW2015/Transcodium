`timescale 1ns/1ps
// Simulation-only access to shadow prediction fields.
module selector(
    input logic clk,reset,start_valid,
    output logic start_ready,
    input logic [8:0] legal,
    input logic [4:0] visible_cols,visible_rows,
    input logic [7:0] min_gain_per_sample,
    input logic [3:0] cost_code, rate_hint,
    input logic [5:0] x, y, cols,
    input logic src_valid,
    output logic src_ready,
    input logic [127:0] src_row,
    input logic ref_valid,
    output logic ref_ready,
    input logic [127:0] ref_column,
    output logic [3:0] candidate,column,
    output logic result_valid,
    input logic result_ready,
    output logic [15:0] baseline_sad,best_sad,selected_sad,
    output logic [3:0] selected,pred,
    output logic near_new,have_two
);
    aligned_sad dut(.*);
    assign pred=dut.pred;
    assign near_new=dut.near_new;
    assign have_two=dut.have_two;
endmodule
