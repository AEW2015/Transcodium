`timescale 1ns/1ps
// Isolated bench. Drive the ingress fault input even though the real LPC7
// shell administers its own faults with encoder_reset. Observe LAST passively.
module lifecycle(
    input logic clk,reset,fault,frame_valid,
    input logic [63:0] frame_id,
    input logic host_valid,host_last,out_ready,
    input logic [31:0] host_data,
    output logic frame_ready,host_ready,out_valid,out_last,error,
    output logic [63:0] out_data,
    output logic put,take,same_bank
);
    ingress_pair #(.WITH_DDR(0),.WITH_CAMERA(0)) dut (
        .clk,.reset,.fault,.frame_valid,.frame_ready,.frame_id,
        .host_valid,.host_last,.host_ready,.host_data,
        .out_ready,.out_valid,.out_last,.out_data,.error,
        .frame_mode(2'd0),.capture_ticks(64'd0),.base_addr(32'd0),
        .camera_valid(1'b0),.camera_last(1'b0),.camera_data(64'd0),
        .arready(1'b0),.rvalid(1'b0),.rdata(256'd0),.rresp(2'd0),.rlast(1'b0),
        .pilot_ready(1'b0));
    assign put = dut.wr_valid && dut.wr_ready;
    assign take = dut.rd_valid && dut.rd_ready;
    assign same_bank = dut.memory.put_q && dut.memory.fetch_q &&
                       dut.memory.odd_wr == dut.memory.odd_rd;
endmodule
