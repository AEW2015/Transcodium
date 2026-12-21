// Compare ordered coefficient intervals and packed bytes on both writer versions.
module av1_q116_coeff_timing_tb;
    timeunit 1ns;
    timeprecision 1ns;

    localparam int BLOCKS = 1020, TOKENS = 16, CAPACITY = 65534;
    logic clk = 0, rst = 1;
    logic tile_init_valid, tile_enable_update, in_valid, coeff_block_finish_valid, out_ready;
    logic in_size32, in_chroma;
    logic [2:0] in_kind;
    logic [4:0] in_context;
    logic [3:0] in_value, in_alphabet;
    wire [1:0] tile_init_ready, coeff_block_active, coeff_block_finish_ready, in_ready;
    wire [1:0] tile_error, out_valid, out_last, interval_fire, carry_write;
    wire [7:0] out_byte [2];
    wire [4:0] block_x [2];
    wire [5:0] block_y [2];
    wire [39:0] interval [2];
    logic [39:0] expected_intervals [BLOCKS*TOKENS];
    logic [7:0] expected_bytes [CAPACITY];

    av1_dc_camera_tile_writer_control #(.CAPACITY(CAPACITY)) control (
        .tile_init_ready(tile_init_ready[0]), .coeff_block_active(coeff_block_active[0]),
        .coeff_block_finish_ready(coeff_block_finish_ready[0]), .in_ready(in_ready[0]),
        .tile_error(tile_error[0]), .out_valid(out_valid[0]), .out_last(out_last[0]), .out_byte(out_byte[0]),
        .block_x(block_x[0]), .block_y(block_y[0]), .tile_length(), .*
    );
    av1_dc_camera_tile_writer #(.CAPACITY(CAPACITY)) candidate (
        .tile_init_ready(tile_init_ready[1]), .coeff_block_active(coeff_block_active[1]),
        .coeff_block_finish_ready(coeff_block_finish_ready[1]), .in_ready(in_ready[1]),
        .tile_error(tile_error[1]), .out_valid(out_valid[1]), .out_last(out_last[1]), .out_byte(out_byte[1]),
        .block_x(block_x[1]), .block_y(block_y[1]), .tile_length(), .*
    );
    assign interval[0] = {control.coeff_before, control.coeff_after, control.coeff_symbol, control.coeff_alphabet};
    assign interval[1] = {candidate.coeff_before, candidate.coeff_after, candidate.coeff_symbol, candidate.coeff_alphabet};
    assign interval_fire[0] = control.coeff_valid && control.coeff_output_ready;
    assign interval_fire[1] = candidate.coeff_valid && candidate.coeff_output_ready;
    assign carry_write[0] = control.writer.ram_write && {1'b0, control.writer.ram_addr} < control.writer.used;
    assign carry_write[1] = candidate.writer.ram_write && {1'b0, candidate.writer.ram_addr} < candidate.writer.used;

    task automatic tick;
        #2 clk = 1;
        #2 clk = 0;
    endtask

    task automatic reset_and_start(input bit update);
        rst = 1;
        in_valid = 0;
        out_ready = 0;
        coeff_block_finish_valid = 0;
        tile_init_valid = 0;
        tick();
        rst = 0;
        tile_enable_update = update;
        tile_init_valid = 1;
        #1;
        if (tile_init_ready != 2'b11 || candidate.coefficient_token_valid || out_valid != 0)
            $fatal(1, "reset failed to cancel the pending block");
        tick();
        tile_init_valid = 0;
    endtask

    task automatic token(input int block, number);
        int variation;
        variation = block*13 + number*7;
        in_size32 = number < 12;
        in_chroma = !in_size32;
        in_context = 5'(block % 25);
        in_kind = 3'd3;
        in_alphabet = 4;
        in_value = 4'((variation ^ (block >> 3)) & 3);
        case (number)
            0: begin in_kind = 3'd7; in_alphabet = 2; in_context = 5'(block % 13); in_value = 0; end
            1: begin in_kind = 3'd0; in_alphabet = 11; in_context = 0; in_value = 4'(1 + block % 10); end
            2: begin in_kind = 3'd2; in_alphabet = 3; in_context = 5'(block % 4); in_value = 4'(block % 3); end
            7: begin in_kind = 3'd4; in_context = 5'(block % 21); end
            13: begin in_kind = 3'd5; in_alphabet = 2; in_context = 5'(block % 3); in_value = 4'(block % 2); end
            14: begin in_kind = 3'd6; in_alphabet = 2; in_context = 0; in_value = 4'(variation % 2); end
            default: ;
        endcase
    endtask

    task automatic reset_with_pending_token;
        reset_and_start(1);
        while (!coeff_block_active[1]) tick();
        token(0, 0);
        in_valid = 1;
        #1;
        if (!in_ready[1]) $fatal(1, "fixture could not queue a coefficient");
        tick();
        if (!candidate.coefficient_token_valid) $fatal(1, "expected a pending coefficient before reset");
        reset_and_start(0);
    endtask

    task automatic run_tile(input int model, input bit stalled, input bit update, output int cycles,
                            output int byte_count, output int carries, output int blocked, ref int control_bytes);
        int block_index = 0, offered = 0, received = 0, full_refills = 0;
        bit holding = 0, hold_byte = 0, last = 0;
        logic [8:0] blocked_byte;
        reset_and_start(update);
        cycles = 0;
        byte_count = 0;
        carries = 0;
        blocked = 0;
        while (!last && cycles < 600000) begin
            if (coeff_block_active[model] && offered < TOKENS && (!stalled || (cycles % 7 != 0 && cycles % 13 != 0)))
                holding = 1;
            in_valid = holding;
            token(block_index, offered);
            coeff_block_finish_valid = block_index < BLOCKS && offered == TOKENS;
            out_ready = !stalled || cycles % 19 < 9;
            #1;
            if (tile_error[model] || (holding && !coeff_block_active[model])) $fatal(1, "writer protocol failed");
            if (coeff_block_active[model] && block_x[model] + 30*block_y[model] !=
                    2*((block_index/4)%15) + (block_index%2) + 30*(2*((block_index/4)/15) + ((block_index/2)%2)))
                $fatal(1, "block coordinate changed");
            if (interval_fire[model]) begin
                if (received >= BLOCKS*TOKENS) $fatal(1, "unexpected coefficient interval");
                if (model == 0) expected_intervals[received] = interval[model];
                else if (interval[model] !== expected_intervals[received]) $fatal(1, "adaptive interval changed");
                received++;
            end
            if (in_valid && in_ready[model]) begin
                if (model == 1 && candidate.coefficient_token_valid) full_refills++;
                offered++;
                holding = 0;
            end else if (in_valid) blocked++;
            if (coeff_block_finish_valid && coeff_block_finish_ready[model]) begin
                block_index++;
                offered = 0;
            end
            if (hold_byte && {out_valid[model], out_last[model], out_byte[model]} !== {1'b1, blocked_byte})
                $fatal(1, "backpressured output byte changed");
            hold_byte = out_valid[model] && !out_ready;
            if (hold_byte) blocked_byte = {out_last[model],out_byte[model]};
            if (out_valid[model] && out_ready) begin
                if (byte_count >= CAPACITY) $fatal(1, "unexpected extra bytes");
                if (model == 0) expected_bytes[byte_count] = out_byte[0];
                else if (byte_count >= control_bytes || out_byte[1] !== expected_bytes[byte_count])
                    $fatal(1, "packed AV1 byte changed");
                byte_count++;
                last = out_last[model];
            end
            if (carry_write[model]) carries++;
            tick();
            cycles++;
        end
        if (!last || block_index != BLOCKS || received != BLOCKS*TOKENS || carries == 0 || blocked == 0)
            $fatal(1, "incomplete writer or test coverage");
        if (model == 0) control_bytes = byte_count;
        else if (byte_count != control_bytes || full_refills == 0) $fatal(1, "writer length or queue coverage differs");
    endtask

    initial begin
        int base_cycles, base_bytes, base_carries, base_blocked, expected;
        int cand_cycles, cand_bytes, cand_carries, cand_blocked;
        reset_with_pending_token();
        for (int stalled = 0; stalled < 2; stalled++) begin
            run_tile(0, 1'(stalled), 1'(stalled), base_cycles, base_bytes, base_carries, base_blocked, expected);
            run_tile(1, 1'(stalled), 1'(stalled), cand_cycles, cand_bytes, cand_carries, cand_blocked, expected);
            if (base_carries != cand_carries) $fatal(1, "range byte carry changed");
            $display("Q116_COEFF_TIMING_PASS stalls=%0d tokens=%0d bytes=%0d carries=%0d control_cycles=%0d candidate_cycles=%0d control_blocked=%0d candidate_blocked=%0d",
                     stalled, BLOCKS*TOKENS, cand_bytes, cand_carries, base_cycles, cand_cycles, base_blocked, cand_blocked);
        end
        $finish;
    end
endmodule
