`timescale 1ns/1ps
module cabac_tb;
    logic clk = 0, reset = 1, start = 0;
    always #5 clk = !clk;
    logic bit_valid = 0, bit_ready, bit_data = 0;
    logic cmd_valid = 0, cmd_ready, cmd_mps = 0;
    logic [1:0] cmd_mode = 0;
    logic [5:0] cmd_probability = 0;
    logic bin_valid, bin_ready = 0, bin_data, bin_mps, error;
    logic [5:0] bin_probability;
    logic [7:0] init_value;
    logic [5:0] slice_qp_y;
    logic [5:0] initialized_probability;
    logic initialized_mps;
    int model_slope, model_intercept, model_state, model_p, i, j;
    int vectors, nc, nb, raw, total = 0, segments = 0;
    int mode, pp, mm, bb, ep, em, count;
    int bit_index = 0;
    logic bits [0:799];

    hevc_cabac dut (.*);
    hevc_context_init init_dut (.init_value, .slice_qp_y,
                               .probability(initialized_probability), .mps(initialized_mps));

    always @(posedge clk) if (bit_valid && bit_ready) bit_index++;
    always @(negedge clk) begin
        bit_valid = bit_index < nb && !start;
        bit_data = bit_index < nb ? bits[bit_index] : 0;
    end

    initial begin
        vectors = $fopen("cabac.txt", "r");
        if (!vectors) $fatal(1, "Missing CABAC vectors");
        for (i = 0; i < 256; i++) begin
            for (j = 0; j < 64; j++) begin
                init_value = i[7:0];
                slice_qp_y = j[5:0];
                model_slope = 5 * (i / 16) - 45;
                model_intercept = 8 * (i % 16) - 16;
                model_state = ((model_slope * (j > 51 ? 51 : j)) >>> 4) + model_intercept;
                if (model_state < 1) model_state = 1;
                if (model_state > 126) model_state = 126;
                model_p = model_state >= 64 ? model_state - 64 : 63 - model_state;
                #1;
                if (initialized_mps !== (model_state >= 64) || initialized_probability !== model_p[5:0])
                    $fatal(1, "Context init %d QP %d wrong", i, j);
            end
        end
        @(negedge clk);
        reset = 0;
        while ($fscanf(vectors, "%d %d", nc, nb) == 2) begin
            for (i = 0; i < nb; i++) begin
                if ($fscanf(vectors, "%d", raw) != 1) $fatal(1, "Short bitstream");
                bits[i] = raw[0];
            end
            @(negedge clk);
            start = 1;
            bit_index = 0;
            @(negedge clk);
            start = 0;
            for (j = 0; j < nc; j++) begin
                if ($fscanf(vectors, "%d %d %d %d %d %d %d", mode, pp, mm, bb, ep, em, count) != 7)
                    $fatal(1, "Short bin vector");
                @(negedge clk);
                cmd_mode = mode[1:0];
                cmd_probability = pp[5:0];
                cmd_mps = mm[0];
                cmd_valid = 1;
                do @(posedge clk); while (!cmd_ready && !error);
                @(negedge clk);
                cmd_valid = 0;
                while (!bin_valid && !error) @(negedge clk);
                repeat (j % 4) @(negedge clk);
                if (error || bin_data !== bb[0] || bin_probability !== ep[5:0] ||
                    bin_mps !== em[0] || bit_index != count)
                    $fatal(1, "CABAC segment=%0d bin=%0d observed=%d,%d,%d,%d expected=%d,%d,%d,%d",
                           segments, j, bin_data, bin_probability, bin_mps, bit_index, bb, ep, em, count);
                bin_ready = 1;
                @(negedge clk);
                bin_ready = 0;
                total++;
            end
            segments++;
        end
        $display("HEVC_CABAC_PASS segments=%0d bins=%0d ctx_init=16384", segments, total);
        $finish;
    end
    initial begin
        #10000000;
        $fatal(1, "CABAC watchdog");
    end
endmodule
