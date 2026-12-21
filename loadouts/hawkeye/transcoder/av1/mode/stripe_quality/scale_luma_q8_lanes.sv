// One pass of the symmetric Q8 luma filter. The caller supplies eight
// samples per lane in source order, with out-of-range indices clamped.
module scale_luma_q8_lanes #(
    parameter int LANES = 4
) (
    input logic clk, rst,
    input logic in_valid,
    output logic in_ready,
    input logic [LANES-1:0][7:0][7:0] in_samples,
    output logic out_valid,
    input logic out_ready,
    output logic [LANES-1:0][7:0] out_pixels
);
    logic [4:0] valid, advance;

    for (genvar stage = 0; stage < 5; ++stage) begin : flow
        assign advance[stage] = out_ready || !(&valid[4:stage]);
    end

    assign in_ready = !rst && advance[0];
    assign out_valid = !rst && valid[4];

    always_ff @(posedge clk) begin
        if (rst) valid <= '0;
        else begin
            if (advance[0]) valid[0] <= in_valid;
            for (int stage = 1; stage < 5; ++stage)
                if (advance[stage]) valid[stage] <= valid[stage - 1];
        end
    end

    for (genvar lane = 0; lane < LANES; ++lane) begin : filter_lane
        logic [8:0] pair_sum [4];
        logic [9:0] times_2;
        logic [12:0] times_11, negative;
        logic [13:0] times_30;
        logic [15:0] times_111;
        logic [16:0] positive_biased;
        logic signed [17:0] rounded;

        always_ff @(posedge clk) begin
            if (advance[0] && in_valid)
                for (int tap = 0; tap < 4; ++tap)
                    pair_sum[tap] <= {1'b0, in_samples[lane][tap]} + {1'b0, in_samples[lane][7 - tap]};

            if (advance[1] && valid[0]) begin
                times_2 <= {pair_sum[0], 1'b0};
                times_11 <= ({4'b0, pair_sum[1]} << 3) + ({4'b0, pair_sum[1]} << 1) + {4'b0, pair_sum[1]};
                times_30 <= ({5'b0, pair_sum[2]} << 5) - ({5'b0, pair_sum[2]} << 1);
                times_111 <= ({7'b0, pair_sum[3]} << 7) - ({7'b0, pair_sum[3]} << 4) - {7'b0, pair_sum[3]};
            end

            if (advance[2] && valid[1]) begin
                negative <= {3'b0, times_2} + times_11;
                positive_biased <= {3'b0, times_30} + {1'b0, times_111} + 17'd128;
            end

            if (advance[3] && valid[2])
                rounded <= $signed({1'b0, positive_biased}) - $signed({5'b0, negative});

            if (advance[4] && valid[3]) begin
                if (rounded < 0) out_pixels[lane] <= 0;
                else if (rounded >= 18'sd65280) out_pixels[lane] <= 255;
                else out_pixels[lane] <= rounded[15:8];
            end
        end
    end
endmodule
