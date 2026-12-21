module i16_pair_map_tb;
    logic clk = 0;
    logic rst = 1;
    logic [1:0] start, in_ready, request, request_ready, response, response_ready;
    logic [1:0] value, error, pair_valid, pair_last, result, result_ready, failed, coded;
    logic [8:0] context_id [2];
    logic [15:0] significant [2];
    logic [3:0] last_position [2];
    logic [4:0] nonzero [2];

    for (genvar category = 0; category < 2; ++category) begin : maps
        avc_cabac_i16_dc_map #(.TAG_BITS(1), .CATEGORY1_AC(category == 1)) dut (
            .clk, .rst, .in_valid(start[category]), .in_ready(in_ready[category]), .in_tag(1'b0),
            .in_coded_known(1'b1), .in_coded(1'b1), .left_available(1'b0), .left_pcm(1'b0),
            .left_i16(1'b0), .left_dc_coded(1'b0), .top_available(1'b0), .top_pcm(1'b0),
            .top_i16(1'b0), .top_dc_coded(1'b0), .bin_req_valid(request[category]),
            .bin_req_ready(request_ready[category]), .bin_req_context(context_id[category]),
            .bin_rsp_valid(response[category]), .bin_rsp_ready(response_ready[category]),
            .bin_rsp_value(value[category]), .bin_rsp_error(error[category]),
            .bin_rsp_pair(pair_valid[category]), .bin_rsp_last(pair_last[category]),
            .out_valid(result[category]), .out_ready(result_ready[category]), .out_tag(),
            .out_error(failed[category]), .out_coded(coded[category]), .out_significant(significant[category]),
            .out_last(last_position[category]), .out_nonzero(nonzero[category])
        );
    end

    task automatic tick();
        #1;
        clk = 1;
        #1;
        clk = 0;
        #1;
    endtask

    task automatic start_block(input bit category, input logic [8:0] first_context);
        if (!in_ready[category]) $fatal(1, "new map owner was not ready");
        start[category] = 1;
        tick();
        start[category] = 0;
        if (!request[category] || context_id[category] != first_context) $fatal(1, "wrong first SIG context");
        request_ready[category] = 1;
        tick();
        request_ready[category] = 0;
    endtask

    task automatic respond(input bit category, first, paired, stop, fault, swap_ready,
                           input int expected_context);
        if (!response_ready[category]) $fatal(1, "no live map response owner");
        response[category] = 1;
        value[category] = first;
        pair_valid[category] = paired;
        pair_last[category] = stop;
        error[category] = fault;
        request_ready[category] = swap_ready;
        #1;
        if (request[category] != (expected_context >= 0) ||
            (expected_context >= 0 && context_id[category] != 9'(expected_context)))
            $fatal(1, "wrong map successor, category=%0d expected=%0d actual=%0d", category, expected_context,
                   context_id[category]);
        tick();
        response[category] = 0;
        request_ready[category] = 0;
        error[category] = 0;
        pair_valid[category] = 0;
        #1;
    endtask

    task automatic expect_result(input bit category, fault, input logic [15:0] flags,
                                 input logic [3:0] last_index, input logic [4:0] count);
        repeat (3) begin
            if (!result[category] || failed[category] != fault || coded[category] != !fault ||
                significant[category] != flags || last_position[category] != last_index || nonzero[category] != count)
                $fatal(1, "wrong held map output category=%0d flags=%h last=%0d count=%0d", category, significant[category],
                       last_position[category], nonzero[category]);
            tick();
        end
        result_ready[category] = 1;
        tick();
        result_ready[category] = 0;
    endtask

    initial begin
        start = 0;
        request_ready = 0;
        response = 0;
        value = 0;
        error = 0;
        pair_valid = 0;
        pair_last = 0;
        result_ready = 0;
        tick();
        rst = 0;
        #1;
        for (int index = 0; index < 2; ++index) begin
            bit kind = 1'(index);
            int base = kind == 0 ? 105 : 120;
            int inferred = kind == 0 ? 15 : 14;
            start_block(kind, 9'(base));
            respond(kind, 1, 0, 0, 0, 1, base + 61);
            respond(kind, 0, 0, 0, 0, 0, base + 1);
            if (!request[kind] || context_id[kind] != 9'(base + 1)) $fatal(1, "backpressure dropped a prepared SIG");
            request_ready[kind] = 1;
            tick();
            request_ready[kind] = 0;
            respond(kind, 1, 1, 1, 0, 1, -1);
            expect_result(kind, 0, 16'h0003, 1, 2);

            start_block(kind, 9'(base));
            for (int position = 0; position < inferred; ++position)
                respond(kind, 1, 1, 0, 0, 1, position + 1 == inferred ? -1 : base + position + 1);
            expect_result(kind, 0, kind == 0 ? 16'hffff : 16'h7fff, 4'(inferred), 5'(inferred + 1));

            start_block(kind, 9'(base));
            respond(kind, 0, 1, 0, 0, 1, -1);
            expect_result(kind, 1, 0, 0, 0);

            start_block(kind, 9'(base));
            respond(kind, 1, 1, 0, 1, 1, -1);
            expect_result(kind, 1, 0, 0, 0);

            start_block(kind, 9'(base));
            rst = 1;
            response[kind] = 1;
            pair_valid[kind] = 1;
            tick();
            if (request[kind] || response_ready[kind] || result[kind]) $fatal(1, "reset exposed a stale pair");
            response[kind] = 0;
            pair_valid[kind] = 0;
            rst = 0;
            #1;
        end
        $display("I16_PAIR_MAP_PASS dc_ac serial_fallback held_successor paired_last paired_tail held_output malformed error reset");
        $finish;
    end
endmodule
