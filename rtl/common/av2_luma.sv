`timescale 1ns/1ps
// Current source plane. The load and transform phases are disjoint.
module av2_luma #(parameter integer LA=16) (
    input wire clk,we,re,input wire [LA-1:0] wr,rd,
    input wire [31:0] data,output wire [31:0] q
);
    wire [15:0] address = 16'(we ? wr : rd);
    logic [1:0] bank;
    wire [31:0] result [0:3];
    always_ff @(posedge clk) if (re) bank <= address[15:14];
    for (genvar i=0;i<(1<<(LA-14));i++) begin : banks
        wire enable=(re||we) && address[15:14]==i;
`ifdef VERILATOR
        logic [31:0] memory[0:16383],d;
        always_ff @(posedge clk) if(enable) begin
            if(we) memory[address[13:0]]<=data;
            else d<=memory[address[13:0]];
        end
        assign result[i]=d;
`else
        SP512K #(.OUTREG("NO_REG"),.GSR("DISABLED"),.ECC_BYTE_SEL("BYTE_EN")) ram (
            .CLK(clk),.AD(address[13:0]),.CS(1'b1),.CE(enable),.WE(we),
            .DI(data),.DO(result[i]),.BYTEEN_N(4'b0),.RSTOUT(1'b0),
            .CEOUT(1'b1),.ERRDECA(),.ERRDECB());
`endif
    end
    assign q=result[bank];
endmodule
