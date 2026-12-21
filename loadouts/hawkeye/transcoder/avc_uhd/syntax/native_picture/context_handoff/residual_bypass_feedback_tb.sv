`timescale 1ns/1ps

module residual_bypass_feedback_lane #(
    parameter bit FORWARD = 1'b0
) (
    input logic clk, rst, start_valid, bit_enable, command_enable,
    input logic request_valid, response_ready,
    input logic [1:0] request_mode,
    input logic [8:0] request_context,
    output logic start_ready, start_done, start_error, request_ready, response_valid,
    output logic response_bin, response_error, command_fire, lookup_valid, update_valid,
    output logic [8:0] update_index, cod_range, cod_offset,
    output logic [5:0] update_state,
    output logic update_mps,
    output logic [31:0] bits_read
);
    logic [8:0] lookup_index;
    logic context_valid, context_cached, context_mps, cached_mps;
    logic [5:0] context_state, cached_state;
    logic [511:0] initialized;
    logic [6:0] contexts[512];
    logic cmd_valid, cmd_ready, arithmetic_ready, cmd_mps;
    logic [1:0] cmd_mode;
    logic [5:0] cmd_state;
    logic rsp_valid, rsp_ready, rsp_bin, rsp_context_valid, rsp_error, rsp_mps;
    logic [5:0] rsp_state;
    logic bit_ready, bit_data;

    assign cmd_ready = command_enable && arithmetic_ready;
    assign command_fire = cmd_valid && cmd_ready;

    function automatic logic source_bit(input logic [31:0] index);
        return index >= 9 && ^((index * 32'h79a39d3b) & 32'h98e8a14c);
    endfunction
    assign bit_data = source_bit(bits_read);

    // Match the original registered context-bank read and warm write-back
    // ordering. Cold values here are valid, deterministic CABAC contexts.
    always_ff @(posedge clk) begin
        if (rst) begin
            bits_read <= 0;
            initialized <= 0;
            context_valid <= 0;
            context_cached <= 0;
            {context_state, context_mps, cached_state, cached_mps} <= 0;
        end else begin
            if (bit_enable && bit_ready) bits_read <= bits_read + 1'b1;
            context_valid <= lookup_valid;
            if (lookup_valid) begin
                context_cached <= initialized[lookup_index];
                {cached_state, cached_mps} <= contexts[lookup_index];
                context_state <= 6'((int'(lookup_index) * 13 + 17) % 63);
                context_mps <= lookup_index[0];
            end
            if (update_valid) begin
                contexts[update_index] <= {update_state, update_mps};
                initialized[update_index] <= 1;
            end
        end
    end

    if (FORWARD) begin : candidate_bridge
        avc_cabac_residual_context bridge (.*);
    end else begin : control_bridge
        avc_cabac_residual_context_control bridge (.*);
    end
    avc_cabac_bin_decoder arithmetic (
        .clk, .rst, .start_valid, .start_ready, .start_done, .start_error,
        .bit_valid(bit_enable), .bit_ready, .bit_data, .cmd_valid(cmd_valid && command_enable),
        .cmd_ready(arithmetic_ready), .cmd_mode, .cmd_state, .cmd_mps,
        .rsp_valid, .rsp_ready, .rsp_bin, .rsp_context_valid, .rsp_state, .rsp_mps,
        .rsp_error, .cod_range, .cod_offset
    );
endmodule

module residual_bypass_feedback_tb;
    logic clk = 0;
    always #2 clk <= !clk;
    logic rst = 1, start_valid = 0, bit_enable = 1, command_enable = 1;
    logic request_valid = 0, response_ready = 1;
    logic [1:0] request_mode = 0;
    logic [8:0] request_context = 0;
    wire [1:0] start_ready, start_done, start_error, request_ready, response_valid;
    wire [1:0] response_bin, response_error, command_fire, lookup_valid, update_valid, update_mps;
    wire [8:0] update_index[2], cod_range[2], cod_offset[2];
    wire [5:0] update_state[2];
    wire [31:0] bits_read[2];
    for (genvar version = 0; version < 2; version++) begin : lanes
        residual_bypass_feedback_lane #(.FORWARD(version == 1)) lane (
            .clk, .rst, .start_valid, .bit_enable, .command_enable, .request_valid, .response_ready,
            .request_mode, .request_context, .start_ready(start_ready[version]), .start_done(start_done[version]),
            .start_error(start_error[version]), .request_ready(request_ready[version]), .response_valid(response_valid[version]),
            .response_bin(response_bin[version]), .response_error(response_error[version]),
            .command_fire(command_fire[version]), .lookup_valid(lookup_valid[version]), .update_valid(update_valid[version]),
            .update_index(update_index[version]), .cod_range(cod_range[version]), .cod_offset(cod_offset[version]),
            .update_state(update_state[version]), .update_mps(update_mps[version]), .bits_read(bits_read[version])
        );
    end

    typedef struct packed {
        logic value, error, commit;
        logic [31:0] bits;
        logic [8:0] range_value, offset_value, index;
        logic [5:0] state;
        logic mps;
    } snapshot_t;
    snapshot_t last_response[2];
    logic [51:0] held_snapshot[2];
    logic [1:0] response_held;
    int cycle, responses[2], response_cycle[2], commands[2], lookups[2];
    int saved_bypasses, gated_bypasses, delayed_bits, stalled_responses, exact_decisions, mixed_responses;

    always @(posedge clk) begin
        cycle <= cycle + 1;
        for (int version = 0; version < 2; version++) begin
            snapshot_t current;
            current = {response_bin[version], response_error[version], update_valid[version],
                       bits_read[version], cod_range[version], cod_offset[version],
                       (update_valid[version] ? update_index[version] : 9'd0),
                       (update_valid[version] ? update_state[version] : 6'd0),
                       (update_valid[version] && update_mps[version])};
            if (rst) begin
                responses[version] <= 0;
                commands[version] <= 0;
                lookups[version] <= 0;
                response_held[version] <= 0;
            end else begin
                if (command_fire[version]) commands[version] <= commands[version] + 1;
                if (lookup_valid[version]) lookups[version] <= lookups[version] + 1;
                if (response_held[version] && (!response_valid[version] ||
                        {current.value, current.error, current.bits, current.range_value, current.offset_value} !==
                        held_snapshot[version]))
                    $fatal(1, "a stalled response changed before acceptance");
                response_held[version] <= response_valid[version] && !response_ready;
                if (response_valid[version] && !response_ready) begin
                    held_snapshot[version] <= {current.value, current.error, current.bits, current.range_value, current.offset_value};
                    if (version == 1) stalled_responses <= stalled_responses + 1;
                end
                if (response_valid[version] && response_ready) begin
                    responses[version] <= responses[version] + 1;
                    response_cycle[version] <= cycle;
                    last_response[version] <= current;
                end
            end
        end
    end

    task automatic initialize;
        @(negedge clk);
        rst = 1;
        request_valid = 0;
        command_enable = 1;
        bit_enable = 1;
        @(negedge clk);
        rst = 0;
        #1ps;
        if (start_ready != 2'b11) $fatal(1, "CABAC reset did not reopen initialization");
        start_valid = 1;
        @(negedge clk);
        start_valid = 0;
        repeat (12) begin
            if (start_done == 2'b11) break;
            @(negedge clk);
        end
        if (start_done != 2'b11 || (|start_error) || bits_read[0] != 9 || bits_read[1] != 9)
            $fatal(1, "CABAC initialization consumed different bits");
    endtask

    task automatic transact(input logic [1:0] mode, input logic [8:0] index,
                            input int command_hold, input int bit_hold, input int response_hold);
        int expected;
        @(negedge clk);
        if (request_ready != 2'b11 || responses[0] != responses[1]) $fatal(1, "unretired prior CABAC command");
        expected = responses[0] + 1;
        request_mode = mode;
        request_context = index;
        request_valid = 1;
        command_enable = command_hold == 0;
        bit_enable = bit_hold == 0;
        response_ready = response_hold == 0;
        for (int elapsed = 1; elapsed <= 40; elapsed++) begin
            @(negedge clk);
            request_valid = 0;
            request_mode = ~mode;
            request_context = ~index;
            command_enable = elapsed >= command_hold;
            bit_enable = elapsed >= bit_hold;
            response_ready = elapsed >= response_hold;
            if (responses[0] == expected && responses[1] == expected) break;
        end
        if (responses[0] != expected || responses[1] != expected || commands[0] != expected || commands[1] != expected ||
            lookups[0] != lookups[1] || last_response[0] !== last_response[1])
            $fatal(1, "response %0d diverged in symbol, context, consumed bits or arithmetic state", expected);
        if (command_hold == 0 && bit_hold == 0 && response_hold == 0) begin
            if (mode == 1) begin
                if (response_cycle[1] + 1 != response_cycle[0]) $fatal(1, "bypass did not save exactly one cycle");
                saved_bypasses++;
            end else if (mode == 0) begin
                if (response_cycle[1] != response_cycle[0]) $fatal(1, "decision schedule changed");
                exact_decisions++;
            end
        end
        if (mode == 1 && command_hold != 0) gated_bypasses++;
        if (mode == 1 && bit_hold != 0) delayed_bits++;
        mixed_responses++;
    endtask

    initial begin
        initialize();
        for (int index = 0; index < 1024; index++) begin
            transact(index % 3 == 2 ? 2'd1 : 2'd0, 9'(index % 173), 0, 0, 0);
        end
        for (int index = 0; index < 300; index++)
            transact(2'd1, 9'd397, index % 3, index % 4, index % 9);
        transact(2'd3, 9'd5, 0, 0, 2);
        if (!last_response[0].error || last_response[0].commit) $fatal(1, "invalid mode incorrectly committed context");

        @(negedge clk);
        command_enable = 0;
        request_valid = 1;
        request_mode = 2'd1;
        @(negedge clk);
        if (request_ready != 0 || responses[0] != commands[0] || responses[1] != commands[1])
            $fatal(1, "reset coverage did not leave an accepted bypass waiting to issue");
        initialize();
        transact(2'd1, 9'd0, 0, 0, 0);
        if (saved_bypasses < 300 || exact_decisions < 600 || gated_bypasses < 175 || delayed_bits < 200 || stalled_responses < 150)
            $fatal(1, "missing coverage: fast=%0d decision=%0d gated=%0d delayed=%0d stalled=%0d",
                   saved_bypasses, exact_decisions, gated_bypasses, delayed_bits, stalled_responses);
        $display("RESIDUAL_BYPASS_PASS responses=%0d saved_bypasses=%0d exact_decisions=%0d gated_bypasses=%0d delayed_bits=%0d stalled_responses=%0d invalid=%0d reset_stalled=%0d",
                 mixed_responses, saved_bypasses, exact_decisions, gated_bypasses, delayed_bits, stalled_responses, 1, 1);
        $finish;
    end
endmodule
