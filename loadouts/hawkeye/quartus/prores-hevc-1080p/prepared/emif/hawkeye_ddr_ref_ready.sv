// The starter monitors the physical 200 MHz reference before releasing EMIF.
module hawkeye_ddr_ref_ready (
    input logic clk_125m,
    input logic reference_clk,
    input logic source_locked,
    output logic reference_ready
);
    logic [7:0] sample_divider = '0;
    always_ff @(posedge reference_clk)
        sample_divider <= sample_divider + 1'b1;

    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [1:0] sample_meta = '0, sample_sync = '0;
    logic previous_sample = 0;
    logic [18:0] startup_count = '0;
    logic [23:0] sample_window = '0;
    logic [16:0] edges_in_window = '0, measured_edges = '0;

    always_ff @(posedge clk_125m) begin
        sample_meta <= {source_locked, sample_divider[7]};
        sample_sync <= sample_meta;
        previous_sample <= sample_sync[0];
        if (!sample_sync[1]) begin
            startup_count <= 0;
            edges_in_window <= 0;
            sample_window <= 0;
            measured_edges <= 0;
        end else begin
            if (!(&startup_count))
                startup_count <= startup_count + 1'b1;
            if (sample_window == 24'd12499999) begin
                sample_window <= 0;
                measured_edges <= edges_in_window;
                edges_in_window <= 0;
            end else begin
                sample_window <= sample_window + 1'b1;
                if (sample_sync[0] && !previous_sample && !(&edges_in_window))
                    edges_in_window <= edges_in_window + 1'b1;
            end
        end
    end

    assign reference_ready = (&startup_count) && sample_sync[1] &&
                             measured_edges >= 17'd77343 && measured_edges <= 17'd78906;
endmodule
