module avc_cabac_context_rom (
    input  logic              clk,
    input  logic              rst,
    input  logic              req_valid,
    input  logic        [1:0] req_model,
    input  logic        [9:0] req_context,
    output logic              rsp_valid,
    output logic              coeff_valid,
    output logic signed [7:0] coeff_m,
    output logic signed [7:0] coeff_n
);
    `include "avc_cabac_context_420_table.svh"

    logic [16:0] entry;
    logic        upper_context;

    always_ff @(posedge clk) begin
        if (req_valid) begin
            entry <= CONTEXT_420[{req_model, req_context[8:0]}];
            upper_context <= req_context[9];
        end
        rsp_valid <= req_valid && !rst;
    end

    assign coeff_valid = rsp_valid && !upper_context && entry[16];
    assign {coeff_m, coeff_n} = coeff_valid ? entry[15:0] : 16'd0;
endmodule
