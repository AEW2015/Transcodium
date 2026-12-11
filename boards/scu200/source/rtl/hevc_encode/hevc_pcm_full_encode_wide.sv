`timescale 1ns/1ps

// 1920x1080 HEVC Main all-PCM diagnostic. Each unsplit 16x16 CTU resets
// the arithmetic engine. Its only adaptive state is the split context,
// which reaches a steady value after the first 61 CTUs of the slice.
module hevc_pcm_full_encode_wide #(
    parameter int TAG_BITS = 32,
    parameter int RESULT_BYTES = 4 * 1024 * 1024
) (
    input logic clk, reset,
    input logic start_valid,
    output logic start_ready,
    input logic start_slot,
    input logic [TAG_BITS-1:0] start_tag,

    output logic fetch_req_valid,
    input logic fetch_req_ready,
    output logic fetch_slot,
    output logic [6:0] fetch_row,
    output logic [4:0] fetch_y_lines,
    input logic fetch_valid,
    output logic fetch_ready,
    input logic [31:0] fetch_word,
    input logic fetch_last, fetch_error,

    output logic beat_valid, beat_last,
    input logic beat_ready,
    output logic [15:0] beat_data,
    output logic [1:0] beat_keep,
    input logic output_fence_valid, output_fence_good,
    output logic output_fence_ready,
    input logic cancel,
    output logic abort_valid,
    input logic abort_ready,
    output logic report_valid, report_good, report_slot,
    output logic [TAG_BITS-1:0] report_tag,
    input logic report_ready
);
    // VPS, SPS, PPS and byte-aligned IDR slice header. The SPS signals a
    // 1920x1088 coded surface cropped to 1920x1080, with PCM filters disabled.
    localparam int PREFIX_BYTES = 93;
    localparam logic [PREFIX_BYTES*8-1:0] PREFIX = 744'h0000000140010c01ffff2160000003009000000300000300ba959409000000014201012160000003009000000300000300baa003c0801107cb96565abc5deb734040000003004000000782000000014401c07181a480000000012801af;
    localparam logic [62*8-1:0] SPLIT_PREFIX = 496'h868b91969ba0a5aaaeb2b6b9bdc0c3c6c9cbced0d2d5d7d9dadcdedfe1e2e4e5e6e7e8e9eaebecedeeefeff0f1f1f2f2f3f3f4f4f5f5f6f6f6f7f7f7f7f8;
    localparam int COUNT_BITS = $clog2(RESULT_BYTES + 1);

    typedef enum logic [3:0] {IDLE, HEADER, LEASE_ROW, CABAC_HI, CABAC_LO,
        READ_WORD, WAIT_WORD, PCM_BYTES, RETURN_ROW, END_HI, END_LO,
        WAIT_FENCE, WAIT_REPORT, ABORTED} state_t;
    state_t state;

    logic source_start_ready, row_valid, row_ready, row_done_ready;
    logic read_valid, read_ready, read_rsp_valid, read_rsp_ready, fence_ready;
    logic [6:0] row_number, column, header_offset;
    logic [13:0] read_address;
    logic [31:0] read_rsp_word, sample_word;
    logic prefetch_issued;
    logic [3:0] next_sample_row;
    logic [1:0] next_plane, next_word_column;
    logic [5:0] split_index;
    logic [3:0] sample_row;
    logic [1:0] plane, word_column, byte_lane, zero_count;
    logic [COUNT_BITS-1:0] output_count;
    logic [7:0] symbol;

    wire luma = plane == 0;
    wire last_word_column = word_column == (luma ? 2'd3 : 2'd1);
    wire last_sample_row = sample_row == (luma ? 4'd15 : 4'd7);
    wire block_end_word = last_word_column && last_sample_row && plane == 2;
    wire prefetch = state == PCM_BYTES && !block_end_word && !prefetch_issued;
    wire raw_valid = state == HEADER || state == CABAC_HI || state == CABAC_LO ||
                     state == PCM_BYTES || state == END_HI || state == END_LO;
    wire capacity_reached = output_count == COUNT_BITS'(RESULT_BYTES);
    logic [1:0] consumed, next_zero;
    logic [7:0] first_byte, second_byte;
    logic first_escape, second_escape, emit_second;
    wire accepted = beat_valid && beat_ready;
    wire symbol_accepted = accepted && consumed != 0;
    wire pop_word = state == PCM_BYTES && accepted &&
                    (int'(byte_lane) + int'(consumed) == 4) && !block_end_word;

    // PCM beats can contain an inserted escape and/or up to two samples.
    // Never cross a 32-bit source-word boundary: the row cache provides the
    // next word independently and can stall on its response.
    always_comb begin
        first_escape = state != HEADER && zero_count == 2 && symbol <= 3;
        first_byte = first_escape ? 8'h03 : symbol;
        next_zero = (state == HEADER || first_byte != 0) ? 0 : zero_count + 1'b1;
        consumed = first_escape ? 0 : 1;
        second_byte = 0;
        second_escape = 0;
        emit_second = state == PCM_BYTES &&
                      (int'(output_count) + 1 < RESULT_BYTES) &&
                      (first_escape || byte_lane != 3);
        if (emit_second) begin
            second_escape = next_zero == 2 &&
                (first_escape ? sample_word[7:0] : sample_word[15:8]) <= 3;
            second_byte = second_escape ? 8'h03 :
                (first_escape ? sample_word[7:0] : sample_word[15:8]);
            if (!second_escape) consumed = consumed + 1'b1;
            next_zero = second_byte == 0 ? next_zero + 1'b1 : 0;
        end
    end

    assign start_ready = !reset && !cancel && state == IDLE && source_start_ready;
    assign beat_valid = !reset && !abort_valid && raw_valid && !capacity_reached;
    assign beat_keep = emit_second ? 2'b11 : 2'b01;
    assign beat_last = beat_valid && state == END_LO && consumed != 0;
    assign beat_data = {second_byte, first_byte};
    assign row_ready = state == LEASE_ROW && !abort_valid;
    assign read_valid = !abort_valid && (state == READ_WORD || prefetch);
    assign read_rsp_ready = state == WAIT_WORD || pop_word || abort_valid || state == ABORTED;
    assign output_fence_ready = state == WAIT_FENCE && fence_ready;
    assign next_word_column = last_word_column ? 0 : word_column + 1'b1;
    assign next_sample_row = !last_word_column ? sample_row :
                             last_sample_row ? 0 : sample_row + 1'b1;
    assign next_plane = last_word_column && last_sample_row ? plane + 1'b1 : plane;

    function automatic logic [13:0] sample_address(
        input logic [1:0] component, input logic [3:0] row, input logic [1:0] x_word
    );
        return component == 0 ? 14'(int'(row) * 480 + int'(column) * 4 + int'(x_word)) :
            14'((component == 1 ? 7680 : 9600) + int'(row) * 240 + int'(column) * 2 + int'(x_word));
    endfunction

    // The row cache holds its registered response with ready low; it acts
    // as a one-word skid buffer while the current sample word is serialized.
    assign read_address = state == PCM_BYTES ? sample_address(next_plane, next_sample_row, next_word_column) :
                                              sample_address(plane, sample_row, word_column);

    always_comb begin
        case (state)
            HEADER: symbol = PREFIX[(PREFIX_BYTES - 1 - int'(header_offset))*8 +: 8];
            CABAC_HI: symbol = SPLIT_PREFIX[(61 - int'(split_index))*8 +: 8];
            PCM_BYTES: symbol = sample_word[7:0];
            END_HI: symbol = 8'hfe;
            default: symbol = 8'h80;
        endcase
    end

    avc_prepared_row_cache #(.TAG_BITS(TAG_BITS)) cache (
        .clk, .reset, .start_valid(start_valid && start_ready), .start_ready(source_start_ready),
        .start_slot, .start_tag, .fetch_req_valid, .fetch_req_ready, .fetch_slot, .fetch_row,
        .fetch_y_lines, .fetch_valid, .fetch_ready, .fetch_word, .fetch_last, .fetch_error,
        .row_valid, .row_ready, .row_number, .read_valid, .read_ready, .read_address,
        .read_rsp_valid, .read_rsp_ready, .read_rsp_word,
        .row_done_valid(state == RETURN_ROW && !abort_valid), .row_done_ready,
        .fence_valid(output_fence_valid && state == WAIT_FENCE), .fence_good(output_fence_good),
        .fence_ready, .cancel(cancel || (raw_valid && capacity_reached)), .abort_valid, .abort_ready,
        .report_valid, .report_good, .report_slot, .report_tag, .report_ready
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            output_count <= 0;
            zero_count <= 0;
            prefetch_issued <= 0;
        end else begin
            if (accepted) begin
                output_count <= output_count + (emit_second ? 2 : 1);
                zero_count <= next_zero;
            end
            if (prefetch && read_ready) prefetch_issued <= 1;
            if (abort_valid) begin
                state <= ABORTED;
                prefetch_issued <= 0;
            end else case (state)
                IDLE: if (start_valid && start_ready) begin
                    header_offset <= 0;
                    column <= 0;
                    split_index <= 0;
                    output_count <= 0;
                    zero_count <= 0;
                    state <= HEADER;
                end
                HEADER: if (symbol_accepted) begin
                    if (header_offset == 7'(PREFIX_BYTES - 1)) state <= LEASE_ROW;
                    else header_offset <= header_offset + 1'b1;
                end
                LEASE_ROW: if (row_valid && row_ready) state <= CABAC_HI;
                CABAC_HI: if (symbol_accepted) state <= CABAC_LO;
                CABAC_LO: if (symbol_accepted) begin
                    if (split_index < 61) split_index <= split_index + 1'b1;
                    plane <= 0;
                    sample_row <= 0;
                    word_column <= 0;
                    state <= READ_WORD;
                end
                READ_WORD: if (read_ready) state <= WAIT_WORD;
                WAIT_WORD: if (read_rsp_valid) begin
                    sample_word <= read_rsp_word;
                    byte_lane <= 0;
                    prefetch_issued <= 0;
                    state <= PCM_BYTES;
                end
                PCM_BYTES: if (symbol_accepted) begin
                    sample_word <= sample_word >> (8 * consumed);
                    byte_lane <= byte_lane + consumed;
                    if (int'(byte_lane) + int'(consumed) == 4) begin
                        prefetch_issued <= 0;
                        if (pop_word && read_rsp_valid) begin
                            sample_word <= read_rsp_word;
                            state <= PCM_BYTES;
                        end else if (prefetch_issued || (prefetch && read_ready)) state <= WAIT_WORD;
                        else state <= READ_WORD;
                        if (!last_word_column) word_column <= word_column + 1'b1;
                        else begin
                            word_column <= 0;
                            sample_row <= sample_row + 1'b1;
                            if (last_sample_row) begin
                                sample_row <= 0;
                                plane <= plane + 1'b1;
                                if (plane == 2) begin
                                    if (column == 119) state <= RETURN_ROW;
                                    else begin
                                        column <= column + 1'b1;
                                        state <= CABAC_HI;
                                    end
                                end
                            end
                        end
                    end
                end
                RETURN_ROW: if (row_done_ready) begin
                    column <= 0;
                    state <= row_number == 67 ? END_HI : LEASE_ROW;
                end
                END_HI: if (symbol_accepted) state <= END_LO;
                END_LO: if (symbol_accepted) state <= WAIT_FENCE;
                WAIT_FENCE: if (output_fence_valid && output_fence_ready) state <= WAIT_REPORT;
                WAIT_REPORT, ABORTED: if (report_valid && report_ready) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
