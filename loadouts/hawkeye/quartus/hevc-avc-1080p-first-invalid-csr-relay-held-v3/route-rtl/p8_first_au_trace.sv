// Passive single-boot observations of the fixed slot-0 diagnostic AU.
module p8_stored_au_trace #(
    parameter bit KEEP_PREDECODED = 0
) (
    input logic clk, rst,
    input logic verified_write, codec_began,
    input logic [63:0] offset,
    input logic [31:0] keep,
    input logic [7:0] keep_lanes,
    input logic [255:0] readback,
    input logic [31:0] verify_metadata,
    output logic [49:0][31:0] csr
);
    logic candidate_q, begin_q, used, invalid, overwrite;
    logic [10:0] offset_q;
    logic [31:0] keep_q, verify_metadata_q;
    logic [7:0] keep_is_lane_q;
    logic fault_valid;
    logic [4:0][31:0] fault_fields;
    logic [2:0] fault_reasons_q;
    logic fault_candidate_q;
    logic [8:0] fault_ordinal_q;
    logic [10:0] fault_offset_q;
    logic [31:0] fault_keep_q, fault_metadata_q;
    logic [255:0] read_q, line_assembly, saved_line;
    logic [8:0] words;
    logic line_valid;
    logic [32:0] line_address;
    logic [39:0][31:0] lines;
    wire complete = words == 9'd487;
    wire [2:0] lane = words[2:0];
    wire [31:0] write_word = read_q[32*lane+:32];
    wire matching_offset = offset_q[10:5] == words[8:3] && (KEEP_PREDECODED || offset_q[4:0] == 0);
    wire correct_order = matching_offset && keep_is_lane_q[lane];
    wire order_fault = candidate_q && !used && !complete && !correct_order;
    wire cutoff_fault = begin_q && !used && !complete;
    wire overwrite_fault = candidate_q && !used && complete;
    logic [255:0] next_assembly;
    always_comb begin
        next_assembly = line_assembly;
        next_assembly[32*lane+:32] = words == 9'd486 ? {24'd0, write_word[7:0]} : write_word;
    end

    // Decode the valid mask at the arrival edge. The observer selects a bit
    // using its current ordinal, so adjacent records still advance in order.
    // Keep the original mask separately for the exact diagnostic record.
    for (genvar byte_lane = 0; byte_lane < 8; byte_lane++) begin : mask_decode
        always_ff @(posedge clk)
            keep_is_lane_q[byte_lane] <= KEEP_PREDECODED ? keep_lanes[byte_lane] : keep == (32'hf << (4 * byte_lane));
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            candidate_q <= 0;
            begin_q <= 0;
            used <= 0;
            invalid <= 0;
            overwrite <= 0;
            words <= 0;
            line_valid <= 0;
            line_assembly <= 0;
            fault_valid <= 0;
            fault_reasons_q <= '0;
            fault_fields <= '0;
        end else begin
            // Decisions advance every cycle, including adjacent faults. Commit
            // the oldest fault one cycle later, using its captured ordinal and
            // metadata, so the live count does not enable the full payload mux.
            fault_reasons_q <= {order_fault, cutoff_fault, overwrite_fault};
            fault_candidate_q <= candidate_q;
            fault_ordinal_q <= words;
            fault_offset_q <= offset_q;
            fault_keep_q <= keep_q;
            fault_metadata_q <= verify_metadata_q;
            if (!fault_valid && |fault_reasons_q) begin
                fault_valid <= 1;
                fault_fields[0] <= {1'b1, fault_reasons_q, fault_candidate_q, 18'd0, fault_ordinal_q};
                fault_fields[1] <= {10'd0, fault_ordinal_q[8:3], 5'd0, fault_candidate_q ? fault_offset_q : 11'd0};
                fault_fields[2] <= fault_candidate_q ? fault_keep_q : 32'd0;
                fault_fields[3] <= 32'hf << {fault_ordinal_q[2:0], 2'b00};
                fault_fields[4] <= fault_candidate_q ? fault_metadata_q : 32'd0;
            end
            candidate_q <= !used && verified_write && offset < 64'd1952;
            begin_q <= codec_began;
            if (!used && verified_write && offset < 64'd1952) begin
                offset_q <= offset[10:0];
                keep_q <= keep;
                verify_metadata_q <= verify_metadata;
                read_q <= readback;
            end
            if (begin_q && !used) begin
                used <= 1;
                if (!complete) invalid <= 1;
            end
            line_valid <= 0;
            if (candidate_q && !used) begin
                if (complete) overwrite <= 1;
                else if (!correct_order) invalid <= 1;
                else if (!invalid && !begin_q) begin
                    words <= words + 1'b1;
                    line_assembly <= next_assembly;
                    if (lane == 7 || words == 9'd486) begin
                        line_valid <= 1;
                        line_address <= {22'd0, offset_q};
                        saved_line <= next_assembly;
                        line_assembly <= '0;
                    end
                end
            end
        end
    end

    hawkeye_ingress_line_trace line_trace (
        .clk, .rst, .start(line_valid), .stop(complete || used),
        .ar_take(line_valid), .ar_address(line_address), .r_take(line_valid), .r_data(saved_line),
        .r_meta(10'd1), .csr(lines)
    );
    assign csr = {fault_fields, 32'h50384631, 32'd0, 32'd1945,
                  {used, complete, invalid, overwrite, 19'd0, words}, 32'h50385331, lines};
endmodule

module p8_decoder_au_trace (
    input logic clk, rst,
    input logic begin_au, end_au,
    input logic [23:0] input_offset,
    input logic [16:0] input_bytes,
    input logic ar_take,
    input logic [32:0] ar_address,
    input logic [7:0] ar_len,
    input logic r_take,
    input logic [255:0] r_data,
    input logic [9:0] r_meta,
    input logic [7:0] status,
    output logic [43:0][31:0] csr
);
    localparam logic [32:0] SLOT = 33'h102000000;
    logic bound, active, finished, invalid;
    logic [5:0] ar_count, r_count;
    logic [7:0] status_q;
    logic [39:0][31:0] lines;
    wire accept_first = begin_au && !bound && input_offset == 0 && input_bytes == 17'd1945;
    wire capture_ar = active && ar_take && ar_count < 6'd61 &&
                      ar_address == SLOT + {22'd0, ar_count, 5'b0} && ar_len == 0;
    wire capture_r = active && r_take && r_count < 6'd61 && (r_count < ar_count || capture_ar);
    // Byte 1944 is the first byte of lane six on the final line.
    wire [255:0] data_masked = r_count == 6'd60 ? {56'd0, r_data[199:0]} : r_data;

    always_ff @(posedge clk) begin
        if (rst) begin
            bound <= 0;
            active <= 0;
            finished <= 0;
            invalid <= 0;
            ar_count <= 0;
            r_count <= 0;
            status_q <= 0;
        end else begin
            if (begin_au && !bound) begin
                bound <= 1;
                active <= accept_first;
                invalid <= !accept_first;
            end
            if (capture_ar) ar_count <= ar_count + 1'b1;
            if (capture_r) r_count <= r_count + 1'b1;
            if (active && ((ar_take && !capture_ar) || (r_take && !capture_r))) invalid <= 1;
            if (active && end_au) begin
                active <= 0;
                finished <= 1;
                status_q <= status;
                if (ar_count != 61 || r_count != 61) invalid <= 1;
            end
        end
    end

    hawkeye_ingress_line_trace line_trace (
        .clk, .rst, .start(accept_first), .stop(end_au && active),
        .ar_take(capture_ar), .ar_address, .r_take(capture_r), .r_data(data_masked), .r_meta, .csr(lines)
    );
    assign csr = {{24'd0, status_q}, 32'd1945,
                  {bound, finished, invalid, 17'd0, ar_count, r_count}, 32'h50384431, lines};
endmodule

module p8_first_au_tag (
    input logic clk, rst, command_take, terminal,
    input hawkeye_frame_pkg::frame_command_t command,
    input hawkeye_frame_pkg::persona_result_t result
);
    logic seen, eligible, done, mismatch;
    logic [7:0] status;
    logic [31:0] length, output_length;
    hawkeye_frame_pkg::frame_tag_t tag;
    logic [7:0][31:0] csr;

    always_ff @(posedge clk) begin
        if (rst) begin
            seen <= 0;
            eligible <= 0;
            done <= 0;
            mismatch <= 0;
            tag <= '0;
            length <= 0;
            output_length <= 0;
            status <= 0;
        end else begin
            if (command_take) begin
                if (seen) mismatch <= 1;
                else begin
                    seen <= 1;
                    eligible <= command.input_address == 0 && command.output_address == 64'hb40000 &&
                                command.input_length == 1945 && !command.eos;
                    length <= command.input_length;
                    tag <= command.tag;
                end
            end
            if (terminal && seen && !done) begin
                mismatch <= mismatch || result.tag != tag || command_take;
                done <= 1;
                output_length <= result.output_length;
                status <= result.status;
            end
        end
    end

    assign csr = {output_length, {24'd0, status}, length, tag.persona_epoch, tag.stream_epoch, tag.sequence_id,
                  {seen, eligible, done, mismatch, 28'd0}, 32'h50385431};
    hawkeye_ingress_trace_jtag #(.INSTANCE(23), .WORDS(8)) tag_diag (.clk, .rst, .csr);
endmodule
