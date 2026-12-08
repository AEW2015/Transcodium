// Passive first-AU recorders for the scratch DDR read and byte-stream boundaries.
// The observer samples transport handshakes. It does not drive them.
module hawkeye_ingress_line_trace (
    input logic clk, rst, start, stop,
    input logic ar_take,
    input logic [32:0] ar_address,
    input logic r_take,
    input logic [255:0] r_data,
    input logic [9:0] r_meta,  // {RID, RRESP, RLAST}
    output logic [39:0][31:0] csr
);
    logic active, sealed;
    logic take_q, stop_q;
    logic [255:0] line_q, first_line, second_line, last_line;
    logic [9:0] meta_q, first_bad_meta;
    logic bad;
    logic [31:0] requests, lines;
    logic [32:0] first_address;
    logic [7:0][31:0] signature;
    wire recording = (active || start) && !sealed && !stop_q;

    always_ff @(posedge clk) begin
        if (rst) begin
            active <= 0;
            sealed <= 0;
            take_q <= 0;
            stop_q <= 0;
            first_line <= 0;
            second_line <= 0;
            last_line <= 0;
            first_bad_meta <= 0;
            bad <= 0;
            requests <= 0;
            lines <= 0;
            first_address <= 0;
            signature <= 0;
        end else begin
            take_q <= recording && r_take;
            stop_q <= active && stop;
            if (recording && r_take) begin
                line_q <= r_data;
                meta_q <= r_meta;
            end
            if (start && !sealed) active <= 1;
            if (active && stop) active <= 0;
            if (stop_q) begin
                active <= 0;
                sealed <= 1;
            end
            if (recording && ar_take) begin
                if (requests == 0) first_address <= ar_address;
                requests <= requests + 1'b1;
            end
            if (take_q) begin
                if (lines == 0) first_line <= line_q;
                if (lines == 1) second_line <= line_q;
                last_line <= line_q;
                if (!bad && meta_q != 10'd1) begin
                    bad <= 1;
                    first_bad_meta <= meta_q;
                end
                lines <= lines + 1'b1;
                for (int lane = 0; lane < 8; ++lane)
                    signature[lane] <= {signature[lane][30:0], signature[lane][31]} ^ line_q[32*lane+:32];
            end
        end
    end

    always_comb begin
        csr = '0;
        csr[0] = 32'h48454c31;  // HEL1
        csr[1] = {sealed, active, bad, lines[28:0]};
        csr[2] = first_address[31:0];
        csr[3] = {21'd0, first_address[32], first_bad_meta};
        csr[4] = requests;
        csr[15:8] = signature;
        csr[23:16] = first_line;
        csr[31:24] = second_line;
        csr[39:32] = last_line;
    end
endmodule

module hawkeye_ingress_byte_trace (
    input logic clk, rst, start, stop,
    input logic take, take_last,
    input logic [7:0] byte_data,
    input logic [7:0] terminal_status,
    input logic [16:0] descriptor_bytes,
    input logic bad_header,
    input logic [15:0] header_bytes,  // {first byte, second byte}
    output logic [31:0][31:0] csr
);
    logic active, sealed, accepted_last, bad;
    logic take_q, stop_q;
    logic [7:0] data_q, status;
    logic [31:0] count, raw_count, signature, bad_offset;
    logic [511:0] prefix_bytes;
    logic [15:0] first_bad_header;
    logic [16:0] byte_limit;
    wire recording = (active || start) && !sealed && !stop_q;

    always_ff @(posedge clk) begin
        if (rst) begin
            active <= 0;
            sealed <= 0;
            accepted_last <= 0;
            bad <= 0;
            take_q <= 0;
            stop_q <= 0;
            status <= 0;
            count <= 0;
            raw_count <= 0;
            signature <= 0;
            bad_offset <= 0;
            prefix_bytes <= 0;
            first_bad_header <= 0;
            byte_limit <= 0;
        end else begin
            take_q <= recording && !accepted_last && take;
            stop_q <= active && stop;
            if (start && !active && !sealed) begin
                active <= 1;
                byte_limit <= descriptor_bytes;
            end
            if (recording && !accepted_last && take) begin
                data_q <= byte_data;
                raw_count <= raw_count + 1'b1;
                if (take_last) accepted_last <= 1;
            end
            if (take_q) begin
                if (count < 64) prefix_bytes[8*count[5:0]+:8] <= data_q;
                signature <= {signature[30:0], signature[31]} ^ {24'd0, data_q};
                count <= count + 1'b1;
            end
            if (active && !bad && bad_header) begin
                bad <= 1;
                // The parser validates the pair after accepting its second byte.
                bad_offset <= raw_count - 32'd2;
                first_bad_header <= header_bytes;
            end
            if (active && stop) begin
                active <= 0;
                status <= terminal_status;
            end
            if (stop_q) begin
                active <= 0;
                sealed <= 1;
            end
        end
    end

    always_comb begin
        csr = '0;
        csr[0] = 32'h48454231;  // HEB1
        csr[1] = {sealed, active, accepted_last, count[28:0]};
        csr[2] = signature;
        csr[3] = bad_offset;
        csr[4] = {bad, 7'd0, status, first_bad_header};
        csr[5] = {15'd0, byte_limit};
        csr[31:16] = prefix_bytes;
    end
endmodule

// Independent read-only transport. The existing mailbox scan crosses TCK
// using its held request/response handshake. This target returns one local
// word per read, with no data or control outputs to the observed circuit.
module hawkeye_ingress_trace_jtag #(
    parameter int INSTANCE = 21,
    parameter int WORDS = 40,
    parameter bit PIPELINE_READOUT = 0
) (
    input logic clk, rst,
    input logic [WORDS-1:0][31:0] csr
);
    wire tck, tdi, tdo, capture_dr, shift_dr, update_dr;
    wire [1:0] ir;
    sld_virtual_jtag #(.sld_auto_instance_index("NO"), .sld_instance_index(INSTANCE), .sld_ir_width(2)) jtag (
        .tck, .tdi, .tdo, .ir_in(ir), .ir_out(2'b0),
        .virtual_state_cdr(capture_dr), .virtual_state_sdr(shift_dr), .virtual_state_udr(update_dr)
    );
    hawkeye_ingress_trace_endpoint #(.WORDS(WORDS), .PIPELINE_READOUT(PIPELINE_READOUT)) endpoint (.*);
endmodule

module hawkeye_ingress_trace_endpoint #(
    parameter int WORDS = 40,
    parameter bit PIPELINE_READOUT = 0
) (
    input logic clk, rst,
    input logic [WORDS-1:0][31:0] csr,
    input logic tck, tdi, capture_dr, shift_dr, update_dr,
    input logic [1:0] ir,
    output logic tdo
);
    logic request_valid, request_ready, request_write;
    logic [7:0] request_address;
    logic response_valid, response_ready, response_error;
    logic [31:0] response_data;
    hawkeye_jtag_mailbox_scan scan (
        .control_clk(clk), .reset_n(!rst), .tck, .tdi, .tdo, .capture_dr, .shift_dr, .update_dr,
        .mailbox_selected(ir == 2'd1), .request_valid, .request_ready, .request_write,
        .request_address, .request_data(), .response_valid, .response_ready, .response_error, .response_data
    );
    if (PIPELINE_READOUT) begin : pipelined_readout
        localparam int BANKS = (WORDS + 7) / 8;
        localparam int BANK_BITS = BANKS > 1 ? $clog2(BANKS) : 1;
        wire [BANKS - 1:0][7:0][31:0] padded_csr = {{(8 * BANKS - WORDS) * 32{1'b0}}, csr};
        (* preserve *) logic [BANKS - 1:0][31:0] bank_data;
        (* preserve *) logic [31:0] held_response_data;
        logic [BANK_BITS - 1:0] bank_select;
        logic request_rejected, held_response_error, bank_pending;
        logic [2:0] stable_delay;

        assign request_ready = !rst && !bank_pending && !(|stable_delay) && !response_valid;

        // Snapshot while the request is accepted. The passive data stages
        // have no reset-conditioned enable. Only locally registered valid
        // stages can forward a snapshot or publish a response.
        always_ff @(posedge clk) begin
            for (int bank = 0; bank < BANKS; ++bank)
                bank_data[bank] <= padded_csr[bank][request_address[2:0]];
            bank_select <= BANK_BITS'(request_address >> 3);
            request_rejected <= request_write || request_address >= 8'(WORDS);
            if (bank_pending) begin
                held_response_data <= request_rejected ? 32'd0 : bank_data[bank_select];
                held_response_error <= request_rejected;
            end
            if (stable_delay[2]) begin
                response_data <= held_response_data;
                response_error <= held_response_error;
            end
        end

        // The held payload cannot change between its launch and destination
        // capture three same-clock edges later. A reset clears only validity.
        // No new request is admitted until the current reply is handed off.
        always_ff @(posedge clk) begin
            if (rst) begin
                bank_pending <= 0;
                stable_delay <= '0;
                response_valid <= 0;
            end else begin
                bank_pending <= request_valid && request_ready;
                stable_delay <= {stable_delay[1:0], bank_pending};
                if (response_valid && response_ready) response_valid <= 0;
                if (stable_delay[2]) response_valid <= 1;
            end
        end
    end else begin : direct_readout
        assign request_ready = !rst && !response_valid;

        always_ff @(posedge clk) begin
            if (rst) begin
                response_valid <= 0;
                response_error <= 0;
                response_data <= 0;
            end else begin
                if (response_valid && response_ready) response_valid <= 0;
                if (request_valid && request_ready) begin
                    response_valid <= 1;
                    response_error <= request_write || request_address >= 8'(WORDS);
                    response_data <= (request_write || request_address >= 8'(WORDS)) ? 32'd0 : csr[$clog2(WORDS)'(request_address)];
                end
            end
        end
    end
endmodule
