// Assert isolation before PR and synchronize release to each EMIF user clock.
// The static controller drains both links before asserting isolate.
module hawkeye_memory_isolation (
    input  logic memory_clk,
    input  logic isolate,
    output logic isolated
);
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [1:0] stages = '1;
    always_ff @(posedge memory_clk or posedge isolate) begin
        if (isolate)
            stages <= '1;
        else
            stages <= {stages[0], 1'b0};
    end
    assign isolated = stages[1];
endmodule
