// Synthetic nine-bit CABAC initials exercise both values of end_of_slice_flag.
module avc_i_slice_terminate_tb;
    logic clk, rst;
    logic slice_valid, slice_ready, setup_valid, setup_ready;
    logic [15:0] first_mb;
    logic mb_valid, mb_ready, mb_retire_valid, mb_retire_ready;
    logic [15:0] mb_address, mb_retire_address;
    logic cmd_valid, cmd_ready, cmd_mps;
    logic [1:0] cmd_mode;
    logic [5:0] cmd_state;
    logic rsp_valid, rsp_ready, rsp_bin, rsp_context_valid, rsp_mps, rsp_error;
    logic [5:0] rsp_state;
    logic start_error, bit_valid, bit_ready, bit_data;
    logic [8:0] cod_range, cod_offset;
    logic done_valid, done_ready;
    logic [15:0] done_last_mb, done_count;
    logic [2:0] done_error;

    avc_i_slice_macroblock_scheduler scheduler (
        .clk, .rst, .slice_valid, .slice_ready, .first_mb, .slice_tag(16'd1), .slice_qpy(6'd26),
        .slice_transform_8x8_allowed(1'b1), .abort_slice(1'b0),
        .setup_valid, .setup_ready, .setup_first_mb(), .setup_tag(), .setup_qpy(),
        .mb_valid, .mb_ready, .mb_address, .mb_x(), .mb_y(), .mb_transform_8x8_allowed(),
        .left_available(), .top_available(), .top_left_available(), .top_right_available(),
        .mb_retire_valid, .mb_retire_ready, .mb_retire_address, .mb_retire_error(1'b0),
        .mb_cmd_valid(1'b0), .mb_cmd_ready(), .mb_cmd_mode('0), .mb_cmd_state('0), .mb_cmd_mps(1'b0),
        .mb_rsp_valid(), .mb_rsp_ready(1'b0), .mb_rsp_bin(), .mb_rsp_context_valid(),
        .mb_rsp_state(), .mb_rsp_mps(), .mb_rsp_error(),
        .cabac_cmd_valid(cmd_valid), .cabac_cmd_ready(cmd_ready), .cabac_cmd_mode(cmd_mode),
        .cabac_cmd_state(cmd_state), .cabac_cmd_mps(cmd_mps),
        .cabac_rsp_valid(rsp_valid), .cabac_rsp_ready(rsp_ready), .cabac_rsp_bin(rsp_bin),
        .cabac_rsp_context_valid(rsp_context_valid), .cabac_rsp_state(rsp_state),
        .cabac_rsp_mps(rsp_mps), .cabac_rsp_error(rsp_error),
        .slice_done_valid(done_valid), .slice_done_ready(done_ready), .slice_done_tag(),
        .slice_done_last_mb(done_last_mb), .slice_done_count(done_count), .slice_done_error(done_error)
    );

    avc_cabac_bin_decoder arithmetic (
        .clk, .rst, .start_valid(setup_valid), .start_ready(), .start_done(setup_ready), .start_error,
        .bit_valid, .bit_ready, .bit_data, .cmd_valid, .cmd_ready, .cmd_mode, .cmd_state, .cmd_mps,
        .rsp_valid, .rsp_ready, .rsp_bin, .rsp_context_valid, .rsp_state, .rsp_mps, .rsp_error, .cod_range, .cod_offset
    );

    initial clk = 0;
    always #5 clk <= ~clk;

    task automatic check_slice(input logic [15:0] start_address, input logic [8:0] seed, input int accesses);
        if (!slice_ready) $fatal(1, "second slice failed to reinitialize");
        slice_valid = 1;
        first_mb = start_address;
        @(negedge clk);
        slice_valid = 0;
        while (!bit_ready) @(negedge clk);
        for (int i = 8; i >= 0; --i) begin
            bit_valid = 1;
            bit_data = seed[i];
            @(negedge clk);
        end
        bit_valid = 0;
        if (start_error) $fatal(1, "valid synthetic arithmetic initialization rejected");
        for (int step = 0; step < accesses; ++step) begin
            while (!mb_valid) @(negedge clk);
            if (mb_address != start_address + 16'(step)) $fatal(1, "arithmetic zero did not advance the address");
            mb_ready = 1;
            @(negedge clk);
            mb_ready = 0;
            if (!mb_retire_ready) $fatal(1, "arithmetic sentinel macroblock did not retire");
            mb_retire_valid = 1;
            mb_retire_address = mb_address;
            @(negedge clk);
            mb_retire_valid = 0;
            if (!cmd_ready || !cmd_valid || cmd_mode != 2 || cmd_state != 0 || cmd_mps != 0)
                $fatal(1, "real arithmetic engine did not receive a contextless terminate");
            @(negedge clk);
            if (!rsp_valid || !rsp_ready || rsp_error || rsp_context_valid || rsp_bin != (step + 1 == accesses) ||
                cod_range != 9'(508 - 2 * step) || cod_offset != seed || bit_ready)
                $fatal(1, "real arithmetic termination result differs from the synthetic reference");
            @(negedge clk);
        end
        if (!done_valid || done_error != 0 || done_count != 16'(accesses) || done_last_mb != start_address + 16'(accesses-1))
            $fatal(1, "real arithmetic terminator did not finish this slice");
        done_ready = 1;
        @(negedge clk);
        done_ready = 0;
    endtask

    initial begin
        rst = 1;
        {slice_valid, mb_ready, mb_retire_valid, bit_valid, bit_data, done_ready} = 0;
        {first_mb, mb_retire_address} = 0;
        repeat (2) @(negedge clk);
        rst = 0;
        @(negedge clk);
        check_slice(16'd239, 9'd507, 2);
        check_slice(16'd32399, 9'd509, 1);
        $display("AVC_SYNTHETIC_TERMINATION_PASS slices=2 zero=1 one=2");
        $finish;
    end

    initial begin
        #100000 $fatal(1, "arithmetic termination sentinel timed out");
    end
endmodule
