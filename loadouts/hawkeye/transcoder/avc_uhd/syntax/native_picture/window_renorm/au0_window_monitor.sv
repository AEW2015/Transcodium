module au0_window_monitor (
    input logic clk, rst, begin_slice, end_slice,
    input logic cmd_valid, cmd_ready,
    input logic [1:0] cmd_mode,
    input logic [2:0] arithmetic_phase,
    input logic [3:0] window_take,
    input logic source_wait
);
    int output_file;
    int unsigned decisions, bypasses, terminations, renorm_ops, fused_renorm_ops, wait_cycles, multilane_shifts;
    int unsigned bits_consumed;
    initial begin
        output_file = $fopen("window-monitor.log", "w");
        if (output_file == 0) $fatal(1, "could not open AU0 arithmetic monitor");
    end
    always @(posedge clk) begin
        if (rst || begin_slice) begin
            decisions <= 0;
            bypasses <= 0;
            terminations <= 0;
            renorm_ops <= 0;
            fused_renorm_ops <= 0;
            wait_cycles <= 0;
            multilane_shifts <= 0;
            bits_consumed <= 0;
        end else if (end_slice) begin
            $fdisplay(output_file, "%0d %0d %0d %0d %0d %0d %0d %0d", decisions, bypasses, terminations, renorm_ops,
                      fused_renorm_ops, wait_cycles, multilane_shifts, bits_consumed);
        end else begin
            if (cmd_valid && cmd_ready) case (cmd_mode)
                0: decisions <= decisions + 1;
                1: bypasses <= bypasses + 1;
                2: terminations <= terminations + 1;
                default: $fatal(1, "unexpected reserved command in the original slice");
            endcase
            if (window_take != 0) begin
                bits_consumed <= bits_consumed + int'(window_take);
                if (arithmetic_phase == 4)
                    renorm_ops <= renorm_ops + 1;
                if (arithmetic_phase == 2 && cmd_mode != 1)
                    fused_renorm_ops <= fused_renorm_ops + 1;
                if (window_take > 1 && arithmetic_phase != 1)
                    multilane_shifts <= multilane_shifts + 1;
            end
            if (source_wait) wait_cycles <= wait_cycles + 1;
        end
    end
endmodule

bind sony_native_row_pixels_tb au0_window_monitor arithmetic_monitor (
    .clk, .rst, .begin_slice(event_valid && event_ready), .end_slice(done_valid && done_ready),
    .cmd_valid(entropy.cmd_valid), .cmd_ready(entropy.cmd_ready), .cmd_mode(entropy.cmd_mode),
    .arithmetic_phase(entropy.decoder.phase), .window_take(entropy.window_take), .source_wait(entropy.window_wait)
);
