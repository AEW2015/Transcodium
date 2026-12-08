`timescale 1ns/1ps

module inter_luma4_native_tb;
    logic clk = 0, rst = 1, start_valid = 0;
    always #2 clk = ~clk;
    logic start_ready, seed_ready;
    logic request, request_ready, response, response_ready, value, error;
    logic arithmetic_ready, context_valid, response_mps;
    logic [5:0] response_state;
    logic [8:0] context_index, range_value, offset_value;
    logic [1:0] mode;
    logic block_valid, block_ready, block_coded, block_last, block_error;
    logic [3:0] block_index;
    logic [15:0] block_significant;
    logic [255:0] block_levels;
    logic pixel_input_ready, pixel_valid, pixel_ready, pixel_error;
    logic [127:0] pixels, weights[1], predicted[16], expected_pixels[16];

    typedef struct packed {
        logic [8:0] context_index;
        logic [6:0] before_state;
        logic value;
        logic [6:0] after_state;
        logic [15:0] bit_cursor;
        logic [8:0] range_value, offset_value;
    } cbf_t;
    cbf_t expected_cbf[16];
    logic [271:0] expected_blocks[16];
    logic [6:0] contexts[460];
    logic [7:0] payload[32768];
    logic [6:0] command_context, pending_context_state;
    logic [8:0] pending_context;
    logic [1:0] pending_mode;
    int bit_cursor, start_bit, end_bit, seed_range, seed_offset, gap, qp;
    int cycles = 0, cbf_count = 0, blocks = 0, levels = 0, request_stalls = 0, output_stalls = 0;
    int pixel_blocks = 0, pixel_stalls = 0;
    string context_file, source_file, cbf_file, block_file, weights_file, prediction_file, pixel_file;
    wire request_gap = (gap != 0) && (cycles % 7 < 3);
    wire release_block = gap == 0 || cycles % 5 == 0;
    wire bit_valid = bit_cursor < end_bit && ((gap == 0) || cycles % (gap + 1) == 0);
    wire bit_data = payload[bit_cursor >> 3][7 - (bit_cursor & 7)];
    logic bit_ready;

    assign request_ready = arithmetic_ready && !request_gap;
    assign command_context = mode == 0 ? contexts[context_index] : 7'd0;
    assign block_ready = release_block && pixel_input_ready;
    assign pixel_ready = gap == 0 || cycles % 5 == 0;

    avc_cabac_inter_luma4 dut (
        .clk, .rst, .start_valid, .start_ready, .coded_pattern(4'hf), .left_coded(4'h0), .top_coded(4'hf),
        .bin_req_valid(request), .bin_req_ready(request_ready), .bin_req_mode(mode), .bin_req_context(context_index),
        .bin_rsp_valid(response), .bin_rsp_ready(response_ready), .bin_rsp_value(value), .bin_rsp_error(error),
        .block_valid, .block_ready, .block_index, .block_coded, .block_significant, .block_levels, .block_last, .block_error
    );
    avc_cabac_bin_decoder arithmetic (
        .clk, .rst, .test_seed_valid(start_valid), .test_seed_range(9'(seed_range)), .test_seed_offset(9'(seed_offset)),
        .start_valid(1'b0), .start_ready(seed_ready), .start_done(), .start_error(), .bit_valid, .bit_ready, .bit_data,
        .cmd_valid(request && !request_gap), .cmd_ready(arithmetic_ready), .cmd_mode(mode),
        .cmd_state(command_context[6:1]), .cmd_mps(command_context[0]),
        .rsp_valid(response), .rsp_ready(response_ready), .rsp_bin(value), .rsp_context_valid(context_valid),
        .rsp_state(response_state), .rsp_mps(response_mps), .rsp_error(error),
        .cod_range(range_value), .cod_offset(offset_value)
    );
    avc_uhd_inter_luma4_reconstruct reconstruction (
        .clk, .reset(rst), .in_valid(block_valid && release_block), .in_ready(pixel_input_ready),
        .qp(6'(qp)), .weights(weights[0]), .prediction(predicted[block_index]), .levels(block_levels),
        .out_valid(pixel_valid), .out_ready(pixel_ready), .pixels, .out_error(pixel_error)
    );

    always @(posedge clk) begin
        cycles <= cycles + 1;
        if (rst) bit_cursor <= start_bit;
        else begin
            if (bit_valid && bit_ready) bit_cursor <= bit_cursor + 1;
            if (request && !request_ready) request_stalls <= request_stalls + 1;
            if (block_valid && !block_ready) output_stalls <= output_stalls + 1;
            if (request && request_ready) begin
                {pending_mode, pending_context, pending_context_state} <= {mode, context_index, command_context};
            end
            if (response && response_ready) begin
                if (error || context_valid !== (pending_mode == 0)) $fatal(1, "CABAC response protocol");
                if (context_valid) contexts[pending_context] <= {response_state, response_mps};
                if (pending_mode == 0 && pending_context >= 93 && pending_context <= 96) begin
                    if (cbf_count >= 16 || expected_cbf[cbf_count] !==
                        {pending_context, pending_context_state, value, response_state, response_mps,
                         16'(bit_cursor), range_value, offset_value})
                        $fatal(1, "original CBF context or arithmetic differed at block %0d", cbf_count);
                    cbf_count <= cbf_count + 1;
                end
            end
            if (block_valid && block_ready) begin
                if (block_error || block_index != 4'(blocks) || {block_significant, block_levels} !== expected_blocks[blocks] ||
                    block_coded !== expected_cbf[blocks].value || block_last !== (blocks == 15))
                    $fatal(1, "original 4x4 luma levels differed at block %0d", blocks);
                blocks <= blocks + 1;
                levels <= levels + $countones(block_significant);
            end
            if (pixel_valid && !pixel_ready) pixel_stalls <= pixel_stalls + 1;
            if (pixel_valid && pixel_ready) begin
                if (pixel_blocks >= 16 || pixel_error || pixels !== expected_pixels[pixel_blocks])
                    $fatal(1, "original 4x4 luma reconstruction differed at block %0d: %h != %h",
                           pixel_blocks, pixels, expected_pixels[pixel_blocks]);
                pixel_blocks <= pixel_blocks + 1;
            end
        end
    end

    initial begin
        if (!$value$plusargs("contexts=%s", context_file) || !$value$plusargs("source=%s", source_file) ||
            !$value$plusargs("cbf=%s", cbf_file) || !$value$plusargs("blocks=%s", block_file) ||
            !$value$plusargs("weights=%s", weights_file) || !$value$plusargs("prediction=%s", prediction_file) ||
            !$value$plusargs("pixels=%s", pixel_file) || !$value$plusargs("qp=%d", qp) ||
            !$value$plusargs("range=%d", seed_range) || !$value$plusargs("offset=%d", seed_offset) ||
            !$value$plusargs("start=%d", start_bit) || !$value$plusargs("end=%d", end_bit) || !$value$plusargs("gap=%d", gap))
            $fatal(1, "missing source-pinned fixture options");
        $readmemh(context_file, contexts);
        $readmemh(source_file, payload);
        $readmemh(cbf_file, expected_cbf);
        $readmemh(block_file, expected_blocks);
        $readmemh(weights_file, weights);
        $readmemh(prediction_file, predicted);
        $readmemh(pixel_file, expected_pixels);
        repeat (2) @(negedge clk);
        rst = 0;
        @(negedge clk);
        if (!seed_ready || !start_ready) $fatal(1, "seed bank or luma parser unavailable");
        start_valid = 1;
        @(negedge clk);
        start_valid = 0;
        wait (blocks == 16 && pixel_blocks == 16);
        @(negedge clk);
        if (cbf_count != 16 || bit_cursor != end_bit || !start_ready ||
            {range_value, offset_value} !== {expected_cbf[15].range_value, expected_cbf[15].offset_value} ||
            (gap != 0 && (request_stalls == 0 || output_stalls == 0)))
            $fatal(1, "unexpected final context, checkpoint or stalls");
        $display("INTER_LUMA4_NATIVE_PASS gap=%0d blocks=%0d levels=%0d pixels=%0d bits=%0d range=%0d offset=%0d cycles=%0d request_stalls=%0d output_stalls=%0d pixel_stalls=%0d",
                 gap, blocks, levels, pixel_blocks * 16, bit_cursor - start_bit, range_value, offset_value, cycles,
                 request_stalls, output_stalls, pixel_stalls);
        $finish;
    end
    initial begin
        #30000;
        $fatal(1, "original inter luma 4x4 replay timed out");
    end
endmodule
