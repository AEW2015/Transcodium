module map_hot_context_tb;
    logic clk = 0, rst = 1;
    logic request_valid = 0, response_ready = 1, cmd_ready = 1;
    logic [8:0] request_context = 0;
    logic context_valid = 0;
    logic rsp_valid = 0, rsp_error = 0;
    logic [5:0] rsp_state = 0;
    logic rsp_mps = 0;
    logic external_write = 0;
    logic [8:0] external_index = 0;
    logic [6:0] external_context = 0;
    logic hot_hit, request_ready, lookup_valid, cmd_valid, rsp_ready, response_valid, response_error, update_valid;
    logic [8:0] update_index;
    logic [6:0] hot_context;
    logic [5:0] cmd_state, update_state;
    logic cmd_mps, update_mps;

    avc_sony_i16_map_hot_context hot (
        .clk, .reset(rst), .write_valid(external_write || update_valid),
        .write_index(external_write ? external_index : update_index),
        .write_context(external_write ? external_context : {update_state, update_mps}),
        .read_index(request_context), .read_hit(hot_hit), .read_context(hot_context)
    );
    avc_cabac_residual_context #(.ENABLE_RECENT_CONTEXT(1'b1)) bridge (
        .clk, .rst, .context_owner_active(1'b1), .hot_hit, .hot_context, .request_valid, .request_ready,
        .request_mode(2'd0), .request_context, .response_valid, .response_ready, .response_bin(), .response_error,
        .lookup_valid, .lookup_index(), .context_valid, .context_state(6'd40), .context_mps(1'b0),
        .context_cached(1'b0), .cached_state(6'd0), .cached_mps(1'b0),
        .update_valid, .update_index, .update_state, .update_mps,
        .cmd_valid, .cmd_ready, .cmd_mode(), .cmd_state, .cmd_mps, .rsp_valid, .rsp_ready,
        .rsp_bin(1'b0), .rsp_context_valid(1'b1), .rsp_error, .rsp_state, .rsp_mps
    );

    task automatic tick;
        #1 clk = 1;
        #1 clk = 0;
        #1;
    endtask

    task automatic shared_write(input logic [8:0] index, input logic [6:0] value);
        external_write = 1;
        external_index = index;
        external_context = value;
        tick();
        external_write = 0;
    endtask

    task automatic expect_update(input logic [8:0] index, input logic [6:0] value);
        if (!rsp_ready || !response_valid || response_error || !update_valid ||
            update_index != index || {update_state, update_mps} != value)
            $fatal(1, "wrong retiring context update at %0d", index);
    endtask

    task automatic expect_command(input logic [6:0] value);
        if (!cmd_valid || lookup_valid || {cmd_state, cmd_mps} != value)
            $fatal(1, "wrong hot/held arithmetic command");
    endtask

    initial begin
        tick();
        rst = 0;
        request_valid = 1;
        request_context = 105;
        #1;
        if (hot_hit || !request_ready || !lookup_valid || cmd_valid)
            $fatal(1, "cold context bypassed the normal lookup");
        tick();
        request_valid = 0;
        context_valid = 1;
        tick();
        context_valid = 0;
        expect_command({6'd40, 1'b0});
        tick();

        // A write from another owner can prime a context in the other bank.
        shared_write(166, {6'd22, 1'b0});
        request_valid = 1;
        request_context = 166;
        rsp_valid = 1;
        rsp_state = 41;
        rsp_mps = 1;
        response_ready = 0;
        #1;
        if (!response_valid || rsp_ready || update_valid || request_ready || cmd_valid)
            $fatal(1, "stalled response admitted replacement");
        tick();
        response_ready = 1;
        #1;
        expect_update(105, {6'd41, 1'b1});
        expect_command({6'd22, 1'b0});
        if (!request_ready || !bridge.forward_hot) $fatal(1, "warm cross-bank turnover was not direct");
        tick();

        // Same index as the retiring bin must use the most recent writeback,
        // even though this index already hits in the mirrored LAST bank.
        rsp_state = 27;
        rsp_mps = 1;
        #1;
        expect_update(166, {6'd27, 1'b1});
        expect_command({6'd27, 1'b1});
        if (!request_ready || !bridge.forward_updated || bridge.forward_hot)
            $fatal(1, "stale hot value beat the current context update");
        tick();

        // Accept a new hot request under a blocked command. Its copied state
        // stays fixed while the mirrored bank and request wires change.
        request_context = 105;
        rsp_state = 28;
        rsp_mps = 0;
        cmd_ready = 0;
        #1;
        expect_update(166, {6'd28, 1'b0});
        expect_command({6'd41, 1'b1});
        if (!request_ready || !bridge.forward_hot) $fatal(1, "blocked hot offer was not admitted");
        tick();
        rsp_valid = 0;
        request_valid = 0;
        request_context = 190;
        shared_write(105, {6'd51, 1'b0});
        expect_command({6'd41, 1'b1});
        cmd_ready = 1;
        tick();

        rsp_valid = 1;
        rsp_error = 1;
        request_valid = 1;
        request_context = 166;
        #1;
        if (!response_valid || !response_error || !rsp_ready || request_ready || cmd_valid || update_valid)
            $fatal(1, "error response launched a hot replacement");
        tick();
        rsp_valid = 0;
        rsp_error = 0;
        request_valid = 0;

        rst = 1;
        tick();
        rst = 0;
        #1;
        if (hot_hit) $fatal(1, "context remained valid across reset");
        for (int index = 0; index < 29; ++index) begin
            shared_write(9'(105 + index), 7'(1 + index));
            shared_write(9'(166 + index), 7'(64 + index));
        end
        for (int index = 0; index < 29; ++index) begin
            request_context = 9'(105 + index);
            #1;
            if (!hot_hit || hot_context != 7'(1 + index)) $fatal(1, "SIG bank aliases or misses");
            request_context = 9'(166 + index);
            #1;
            if (!hot_hit || hot_context != 7'(64 + index)) $fatal(1, "LAST bank aliases or misses");
        end
        for (int index = 0; index < 4; ++index) begin
            case (index)
                0: request_context = 104;
                1: request_context = 134;
                2: request_context = 165;
                default: request_context = 195;
            endcase
            shared_write(request_context, 7'h7f);
            #1;
            if (hot_hit) $fatal(1, "out-of-range write polluted the map bank");
        end
        $display("MAP_HOT_CONTEXT_PASS entries=58 range_fenceposts=4 cold_misses=1 warm_turnover=1 forwarding_priority=1 held_command=1 stalled_response=1 error_suppression=1 reset_invalidated=1");
        $finish;
    end
endmodule
