// One external spool slot. Invalidate the slot and quiesce its memory adapter
// together on reset. Addresses are relative 32-bit word indices.
module avc_uhd_au0_annexb_admission #(
    parameter bit [21:0] MAX_AU_BYTES = 22'd2227972,
    parameter bit [21:0] MAX_SPOOL_WORDS = MAX_AU_BYTES
) (
    input logic clk, reset,
    input logic load_valid,
    output logic load_ready,
    input logic byte_valid, byte_last,
    input logic [7:0] byte_data,
    output logic byte_ready,
    output logic spool_write_valid,
    input logic spool_write_ready, spool_write_drained, spool_write_error,
    output logic [21:0] spool_write_addr,
    output logic [31:0] spool_write_data,
    output logic admitted_valid,
    input logic admitted_ready,
    output logic reject_valid,
    input logic reject_ready,
    input logic picture_retired,
    output logic signed [6:0] cb_offset, cr_offset,
    output logic [127:0] i16_weights, cb_weights, cr_weights,
    output logic [511:0] i8_weights,
    output logic [7:0] lane_event_valid,
    input logic [7:0] lane_event_ready,
    output logic [7:0][143:0] lane_event_prefix,
    output logic [7:0][4:0] lane_event_count, lane_event_cabac_start,
    output logic [7:0] lane_event_prefix_last,
    output logic [7:0][5:0] lane_event_qp,
    output logic [7:0] lane_data_valid,
    input logic [7:0] lane_data_ready,
    output logic [7:0][23:0] lane_data,
    output logic [7:0][1:0] lane_data_count,
    output logic [7:0] lane_data_last, lane_data_error,
    output logic [7:0] spool_read_valid,
    input logic [7:0] spool_read_ready,
    output logic [7:0][21:0] spool_read_addr,
    input logic [7:0] spool_response_valid, spool_response_error,
    output logic [7:0] spool_response_ready,
    input logic [7:0][31:0] spool_response_data,
    output logic distribution_done
);
    typedef enum logic [2:0] {IDLE, SCAN, FENCE, ADMIT, DISTRIBUTE, RETIRE, REJECT} state_t;
    state_t state;
    logic scan_reset, scan_byte_ready, input_ended, saw_au_end, scan_bad, saw_sps;
    logic [21:0] bytes_consumed;
    logic event_valid, event_ready, event_prefix_last, event_transform8x8, event_scaling_matrix;
    logic [2:0] event_error;
    logic [4:0] event_type, event_prefix_bytes, event_cabac_start;
    logic [3:0] event_slice_type;
    logic [7:0] event_pps_id, event_pps_scaling_start, event_profile;
    logic [8:0] event_width_mbs, event_height_mbs;
    logic [15:0] event_first_mb, event_idr_id, common_idr_id;
    logic [5:0] event_qp;
    logic signed [6:0] event_pps_chroma_offset;
    logic [143:0] event_prefix;
    logic headers_idle, take_token, au_end, framing_error;
    logic data_valid, data_ready, data_last, data_error;
    logic [1:0] data_count;
    logic [23:0] data_bytes;
    logic pps_supported, pps_start, pps_ready, pps_data_ready, pps_forwarding;
    logic pps_done, pps_error, lookup_valid;
    logic [7:0] lookup_pps, common_pps;
    logic slice_supported, capture_vcl, store_tail;
    logic [3:0] slices_seen;
    logic [2:0] capture_lane;
    logic [7:0] lanes_closed, header_sent, lane_done, read_offered, read_pending, held_valid;
    logic [15:0] expected_mb;
    logic [21:0] words_written;
    logic [7:0][21:0] tail_begin, tail_end, read_cursor;
    logic [7:0][27:0] held_token;

    assign scan_reset = reset || state == IDLE;
    assign load_ready = !reset && state == IDLE;
    assign byte_ready = !reset && state == SCAN && !input_ended && scan_byte_ready;
    assign event_ready = state == SCAN && pps_ready;
    assign pps_supported = event_type == 8 && event_error == 0 &&
                           event_transform8x8 && event_scaling_matrix;
    assign pps_start = event_valid && event_ready && pps_supported && slices_seen == 0;
    assign lookup_pps = state == SCAN && event_valid && event_type == 5 ? event_pps_id : common_pps;
    assign slice_supported = event_type == 5 && event_error == 0 && saw_sps && lookup_valid &&
                             (event_slice_type == 2 || event_slice_type == 7) &&
                             slices_seen < 8 && event_first_mb == expected_mb &&
                             (slices_seen == 0 ||
                              (event_pps_id == common_pps && event_idr_id == common_idr_id));
    assign store_tail = state == SCAN && capture_vcl && !data_error &&
                        words_written < MAX_SPOOL_WORDS;
    assign spool_write_valid = !reset && data_valid && store_tail;
    assign spool_write_addr = words_written;
    assign spool_write_data = {4'd0, data_error, data_last, data_count, data_bytes};
    assign data_ready = state == SCAN && (pps_forwarding ? pps_data_ready :
                                          (!store_tail || spool_write_ready));
    assign admitted_valid = !reset && state == ADMIT;
    assign reject_valid = !reset && state == REJECT;
    assign distribution_done = state == DISTRIBUTE && &lane_done;

    // The parser variant adds a named WAIT_NAL observation to the pinned parser.
    /* verilator lint_off PINMISSING */
    ingress_tb ingress (
        .clk, .reset(scan_reset), .byte_valid(byte_valid && state == SCAN && !input_ended),
        .byte_ready(scan_byte_ready), .byte_data, .byte_last,
        .event_valid, .event_ready, .event_error, .event_nal_type(event_type), .event_pps_id,
        .event_profile, .event_width_mbs, .event_height_mbs, .event_transform8x8, .event_scaling_matrix,
        .event_pps_chroma_offset, .event_pps_scaling_start, .event_first_mb, .event_idr_id,
        .event_slice_type, .event_slice_qp_y(event_qp), .event_cabac_start_byte(event_cabac_start),
        .event_prefix, .event_prefix_bytes, .event_prefix_last, .headers_idle,
        .slice_data_valid(data_valid), .slice_data_ready(data_ready),
        .slice_data(data_bytes), .slice_data_count(data_count), .slice_data_last(data_last),
        .slice_data_error(data_error), .take_token, .au_end, .framing_error
    );
    avc_sony_live_pps pps (
        .clk, .reset(scan_reset), .start_valid(pps_start), .start_ready(pps_ready),
        .pps_id(event_pps_id), .prefix(event_prefix), .prefix_count(event_prefix_bytes),
        .prefix_last(event_prefix_last), .scaling_start(event_pps_scaling_start),
        .first_chroma_offset(event_pps_chroma_offset),
        .data_valid(data_valid && pps_forwarding), .data_ready(pps_data_ready),
        .data_last, .data_error, .data_count, .data(data_bytes),
        .lookup_id(lookup_pps), .lookup_valid, .cb_offset, .cr_offset,
        .i16_weights, .cb_weights, .cr_weights, .i8_weights,
        .done_valid(pps_done), .done_error(pps_error)
    );
    /* verilator lint_on PINMISSING */

    for (genvar lane = 0; lane < 8; lane++) begin : lanes
        assign lane_event_valid[lane] = !reset && state == DISTRIBUTE && !picture_retired &&
                                        !header_sent[lane];
        assign spool_read_valid[lane] = !reset && (read_offered[lane] ||
                                        (state == DISTRIBUTE && !picture_retired &&
                                         header_sent[lane] && !lane_done[lane] &&
                                         !read_pending[lane] && !held_valid[lane] &&
                                         read_cursor[lane] < tail_end[lane]));
        assign spool_read_addr[lane] = read_cursor[lane];
        assign spool_response_ready[lane] = !reset && (state == RETIRE || state == DISTRIBUTE) &&
                                             read_pending[lane] && !held_valid[lane];
        assign lane_data_valid[lane] = !reset && state == DISTRIBUTE && !picture_retired &&
                                       held_valid[lane];
        assign {lane_data_error[lane], lane_data_last[lane],
                lane_data_count[lane], lane_data[lane]} = held_token[lane];
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            input_ended <= 0;
            saw_au_end <= 0;
            scan_bad <= 0;
            saw_sps <= 0;
            bytes_consumed <= '0;
            words_written <= '0;
            pps_forwarding <= 0;
            capture_vcl <= 0;
            capture_lane <= '0;
            slices_seen <= '0;
            expected_mb <= '0;
            common_pps <= '0;
            common_idr_id <= '0;
            lanes_closed <= '0;
            header_sent <= '0;
            lane_done <= '0;
            read_offered <= '0;
            read_pending <= '0;
            held_valid <= '0;
        end else case (state)
            IDLE: if (load_valid) begin
                state <= SCAN;
                input_ended <= 0;
                saw_au_end <= 0;
                scan_bad <= 0;
                saw_sps <= 0;
                bytes_consumed <= '0;
                words_written <= '0;
                pps_forwarding <= 0;
                capture_vcl <= 0;
                slices_seen <= '0;
                expected_mb <= '0;
                lanes_closed <= '0;
            end
            SCAN: begin
                if (byte_valid && byte_ready) begin
                    if (bytes_consumed < MAX_AU_BYTES)
                        bytes_consumed <= bytes_consumed + 1'b1;
                    else
                        scan_bad <= 1;
                    if (byte_last)
                        input_ended <= 1;
                end
                if (take_token) begin
                    if (au_end)
                        saw_au_end <= 1;
                    if (framing_error)
                        scan_bad <= 1;
                end
                if (spool_write_error)
                    scan_bad <= 1;
                if (pps_done) begin
                    pps_forwarding <= 0;
                    if (pps_error)
                        scan_bad <= 1;
                end
                if (event_valid && event_ready) begin
                    if (event_error != 0 || event_type == 1 ||
                        (event_type == 8 && !pps_start))
                        scan_bad <= 1;
                    if (event_type == 7) begin
                        if (slices_seen == 0 && event_profile == 100 &&
                            event_width_mbs == 240 && event_height_mbs == 135)
                            saw_sps <= 1;
                        else
                            scan_bad <= 1;
                    end
                    if (pps_start)
                        pps_forwarding <= !event_prefix_last;
                    if (event_type == 5) begin
                        if (slice_supported) begin
                            common_pps <= event_pps_id;
                            common_idr_id <= event_idr_id;
                            lanes_closed[slices_seen[2:0]] <= event_prefix_last;
                            lane_event_prefix[slices_seen[2:0]] <= event_prefix;
                            lane_event_count[slices_seen[2:0]] <= event_prefix_bytes;
                            lane_event_cabac_start[slices_seen[2:0]] <= event_cabac_start;
                            lane_event_prefix_last[slices_seen[2:0]] <= event_prefix_last;
                            lane_event_qp[slices_seen[2:0]] <= event_qp;
                            tail_begin[slices_seen[2:0]] <= words_written;
                            tail_end[slices_seen[2:0]] <= words_written;
                            slices_seen <= slices_seen + 1'b1;
                            expected_mb <= expected_mb + (slices_seen == 0 ? 16'd3840 : 16'd4080);
                            capture_vcl <= !event_prefix_last;
                            capture_lane <= slices_seen[2:0];
                        end else begin
                            scan_bad <= 1;
                        end
                    end
                end
                if (data_valid && data_ready && capture_vcl) begin
                    if (data_error || words_written == MAX_SPOOL_WORDS)
                        scan_bad <= 1;
                    if (spool_write_valid) begin
                        words_written <= words_written + 1'b1;
                        tail_end[capture_lane] <= words_written + 1'b1;
                    end
                    if (data_last) begin
                        capture_vcl <= 0;
                        lanes_closed[capture_lane] <= 1;
                    end
                end
                if (input_ended && saw_au_end && headers_idle && !pps_forwarding && pps_ready)
                    state <= FENCE;
            end
            FENCE: begin
                if (spool_write_error)
                    scan_bad <= 1;
                if (spool_write_drained) begin
                    if (scan_bad || spool_write_error || !(&lanes_closed) || !lookup_valid)
                        state <= REJECT;
                    else
                        state <= ADMIT;
                end
            end
            REJECT: if (reject_ready)
                state <= IDLE;
            ADMIT: if (admitted_ready) begin
                state <= DISTRIBUTE;
                header_sent <= '0;
                lane_done <= '0;
                read_offered <= '0;
                read_pending <= '0;
                held_valid <= '0;
                read_cursor <= tail_begin;
            end
            DISTRIBUTE: begin
                for (int lane = 0; lane < 8; lane++) begin
                    read_offered[lane] <= spool_read_valid[lane] && !spool_read_ready[lane];
                    if (lane_event_valid[lane] && lane_event_ready[lane]) begin
                        header_sent[lane] <= 1;
                        lane_done[lane] <= lane_event_prefix_last[lane];
                    end
                    if (spool_read_valid[lane] && spool_read_ready[lane]) begin
                        read_pending[lane] <= 1;
                        read_cursor[lane] <= read_cursor[lane] + 1'b1;
                    end
                    if (spool_response_valid[lane] && spool_response_ready[lane]) begin
                        read_pending[lane] <= 0;
                        held_valid[lane] <= 1;
                        if (spool_response_error[lane] || spool_response_data[lane][31:27] != 0 ||
                            spool_response_data[lane][26] != (read_cursor[lane] == tail_end[lane]) ||
                            (!spool_response_data[lane][26] && spool_response_data[lane][25:24] == 0))
                            held_token[lane] <= {1'b1, 1'b1, 26'd0};
                        else
                            held_token[lane] <= spool_response_data[lane][27:0];
                    end
                    if (lane_data_valid[lane] && lane_data_ready[lane]) begin
                        held_valid[lane] <= 0;
                        if (lane_data_last[lane])
                            lane_done[lane] <= 1;
                    end
                end
                if (picture_retired) begin
                    state <= RETIRE;
                    held_valid <= '0;
                end
            end
            RETIRE: begin
                read_offered <= read_offered & ~spool_read_ready;
                read_pending <= (read_pending & ~(spool_response_valid & spool_response_ready)) |
                                (read_offered & spool_read_ready);
                if ((read_offered | read_pending) == 0)
                    state <= IDLE;
            end
            default: state <= IDLE;
        endcase
    end
endmodule
