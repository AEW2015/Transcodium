// 256-bit, DWORD-aligned AMD PCIE4CE requester and BAR0 test controller.
module lite_dma (
    input  logic         clk, reset, bme,
    input  logic [1:0]   max_payload,
    input  logic [2:0]   max_read_request,
    input  logic [255:0] cq_data,
    input  logic [87:0]  cq_user,
    input  logic [7:0]   cq_keep,
    input  logic         cq_last, cq_valid,
    output logic         cq_ready,
    output logic [255:0] cc_data,
    output logic [7:0]   cc_keep,
    output logic         cc_valid,
    input  logic         cc_ready,
    output logic [255:0] rq_data,
    output logic [7:0]   rq_keep,
    output logic [61:0]  rq_user,
    output logic         rq_last, rq_valid,
    input  logic         rq_ready,
    input  logic [255:0] rc_data,
    input  logic [42:0]  rc_user,
    input  logic         rc_valid
);
    localparam logic [31:0] SIGNATURE = 32'h53434404;
    typedef enum logic [2:0] {IDLE, LOAD, REQUEST, PAYLOAD, FENCE, DRAIN} state_t;
    state_t state;

    logic [67:0] descriptors [0:15]; // {pages[15:0], address[63:12]}
    logic [51:0] staging_addr, page;
    logic [15:0] pages;
    logic [3:0] index, last_index;
    logic [11:0] page_offset;
    logic [31:0] pattern, cycles, bytes;
    logic [31:0] received_dwords;
    logic [6:0] outstanding;
    logic write_mode, camera_mode, done, error;
    logic [10:0] camera_x;
    logic [11:0] camera_y;
    logic [31:0] camera_fence_word;
    logic [31:0] camera_pixels_low, camera_pixels_high;
    logic [2:0] write_size, read_size; // log2(bytes / 128)
    logic [7:0] payload_left;         // 16-byte units, including last half beat
    logic cq_head, rc_open, rc_saved_final, rc_saved_bad;
    logic [31:0] packed_beats;
    logic [15:0] descriptor_valid;
    logic [2:0] rc_position;
    logic compare_pipe, error_pipe;
    logic [1:0] finish_pipe;
    logic [7:0] match_pipe;
    logic [3:0] count_pipe;

    wire busy = state != IDLE;
    wire [6:0] bar_word = cq_data[8:2];
    wire bar0 = cq_data[114:104] == 0 && cq_data[16:9] == 0;
    wire cq_accept = cq_ready && cq_valid;
    wire csr_write = cq_accept && cq_head && cq_last && bar0 && cq_data[78:75] == 4'd1 &&
                     cq_data[74:64] == 11'd1 && cq_user[3:0] == 4'hf &&
                     cq_keep == 8'h1f;
    wire csr_read = cq_accept && cq_head && cq_last && cq_data[78:75] == 4'd0;
    wire [3:0] write_index = bar_word[5:2] - 4'd8;
    wire [31:0] csr_data = cq_data[159:128];
    wire valid_read = bar0 && cq_data[74:64] == 11'd1 && cq_user[3:0] == 4'hf;
    wire start = csr_write && bar_word == 1 && csr_data[0] && !busy && bme;
    // Each transaction is a power of two and remains within a host page.
    wire [2:0] size_code = write_mode ? write_size : read_size;
    // PG213 reserves 128 completion headers and 32 KiB of data.
    // A read can split on every 64-byte RCB. Reserve worst-case header
    // space from acceptance until the final RC beat leaves the hard block.
    wire [6:0] read_limit = 7'd64 >> read_size;
    wire [12:0] chunk_bytes = 13'd128 << size_code;
    wire [12:0] next_offset = {1'b0, page_offset} + chunk_bytes;
    wire header_fire = rq_valid && rq_ready && state == REQUEST;
    wire fence_fire = rq_valid && rq_ready && state == FENCE;
    wire data_fire = rq_valid && rq_ready && state == PAYLOAD;
    wire issue_read = (header_fire && !write_mode) || fence_fire;
    wire end_chunk = (header_fire && !write_mode) || (data_fire && rq_last);
    wire [67:0] descriptor = descriptors[index];
    // PG213 256-bit RC framing. A new upper packet can share a beat
    // with the tail of the preceding packet. The hard block supplies
    // byte enables for payload only and always drives TKEEP high.
    wire lower_start = rc_user[32] && !rc_open;
    wire upper_start = rc_user[33] || (rc_user[32] && rc_open);
    wire lower_end = rc_user[34];
    wire upper_end = rc_user[38];
    wire lower_final = rc_open ? rc_saved_final : rc_data[30];
    wire upper_final = rc_data[158];
    wire lower_bad = rc_open ? rc_saved_bad :
                        (rc_data[15:12] != 0 || rc_data[46:43] != 0);
    wire upper_bad = rc_data[143:140] != 0 || rc_data[174:171] != 0;
    wire [2:0] lower_position = rc_open ? rc_position : rc_data[4:2] - 3'd3;
    wire [2:0] upper_position = rc_data[132:130] - 3'd7;
    wire [6:0] retired = {5'b0, finish_pipe};
    wire [7:0] read_balance = {1'b0, outstanding} + {7'b0, issue_read};

    // 3840x2160 YUYV. Each tile covers eight pixels. The frame seed
    // advances the bands horizontally and the checkerboard vertically.
    function automatic logic [31:0] camera_tile(
        input logic [8:0] tile_x, input logic [11:0] y, input logic [7:0] phase);
        logic [8:0] moving_x;
        logic [7:0] luma, u, v;
        moving_x = tile_x + {1'b0, phase};
        case (moving_x[8:6])
            3'd0: {luma,u,v} = {8'd180,8'd128,8'd128};
            3'd1: {luma,u,v} = {8'd168,8'd44,8'd136};
            3'd2: {luma,u,v} = {8'd145,8'd147,8'd44};
            3'd3: {luma,u,v} = {8'd118,8'd63,8'd84};
            3'd4: {luma,u,v} = {8'd84,8'd193,8'd172};
            3'd5: {luma,u,v} = {8'd65,8'd109,8'd212};
            3'd6: {luma,u,v} = {8'd41,8'd212,8'd120};
            default: {luma,u,v} = {8'd32,8'd128,8'd128};
        endcase
        if (moving_x[3] ^ y[6] ^ phase[3])
            luma = luma ^ 8'h10;
        camera_tile = {v,luma,u,luma};
    endfunction

    assign camera_pixels_low = camera_tile(camera_x[10:2], camera_y, pattern[7:0]);
    assign camera_pixels_high = camera_tile(camera_x[10:2] + 1'b1, camera_y, pattern[7:0]);
    wire [11:0] next_camera_x = {1'b0, camera_x} +
        ((data_fire && rq_keep == 8'hff) ? 12'd8 : 12'd4);

    logic [31:0] csr_readback;
    always_comb begin
        case (bar_word)
            0: csr_readback = SIGNATURE;
            1: csr_readback = {29'b0, error, done, busy};
            2: csr_readback = pattern;
            3: csr_readback = bytes;
            4: csr_readback = cycles;
            5: csr_readback = {25'b0, bme, max_read_request, max_payload, 1'b0};
            6: csr_readback = received_dwords;
            7: csr_readback = packed_beats;
            default: csr_readback = 0;
        endcase
    end

    assign cq_ready = !cc_valid || cc_ready;
    assign cc_keep = cc_data[42:32] == 11'd1 ? 8'h0f : 8'h07;
    always_ff @(posedge clk) begin
        if (reset) begin
            cc_valid <= 0;
            cq_head <= 1;
        end else begin
            if (cq_accept)
                cq_head <= cq_last;
            if (cc_ready)
                cc_valid <= 0;
            if (csr_read) begin
                cc_valid <= 1;
                cc_data <= 0;
                cc_data[6:0] <= cq_data[6:0];
                cc_data[9:8] <= cq_data[1:0];
                cc_data[28:16] <= valid_read ? 13'd4 : 13'd0;
                cc_data[42:32] <= valid_read ? 11'd1 : 11'd0;
                cc_data[31] <= cq_data[79];
                cc_data[47] <= cq_data[127];
                cc_data[45:43] <= valid_read ? 3'd0 : 3'd1;
                cc_data[63:48] <= cq_data[95:80];
                cc_data[71:64] <= cq_data[103:96];
                cc_data[91:89] <= cq_data[123:121];
                cc_data[94:92] <= cq_data[126:124];
                cc_data[127:96] <= csr_readback;
            end
        end
    end

    always_comb begin
        rq_valid = (state == REQUEST && (write_mode || outstanding < read_limit)) ||
                   state == PAYLOAD || state == FENCE;
        rq_user = 0;
        rq_keep = 8'h0f;
        rq_last = 1;
        rq_data = 0;
        if (state == PAYLOAD) begin
            // First four dwords travelled alongside the requester descriptor.
            for (int lane = 0; lane < 8; lane++)
                rq_data[32*lane +: 32] = camera_mode ?
                    (lane < 4 ? camera_pixels_low : camera_pixels_high) :
                    (pattern ^ 32'((lane + 4) % 8));
            rq_last = payload_left <= 2;
            rq_keep = payload_left == 1 ? 8'h0f : 8'hff;
        end else begin
            rq_data[63:2] = {page, page_offset[11:2]};
            rq_data[74:64] = state == FENCE ? 11'd1 : (11'd32 << size_code);
            rq_user[3:0] = 4'hf;
            rq_user[7:4] = state == FENCE ? 4'h0 : 4'hf;
            if (state == REQUEST && write_mode) begin
                rq_data[78:75] = 4'd1;
                for (int lane = 0; lane < 4; lane++)
                    rq_data[128 + 32*lane +: 32] = camera_mode ? camera_pixels_low :
                                                            (pattern ^ 32'(lane));
                rq_keep = 8'hff;
                rq_last = 0;
            end
        end
    end

    logic [7:0] payload_words, payload_matches;
    always_comb begin
        for (int lane = 0; lane < 8; lane++) begin
            logic [3:0] enables;
            logic [2:0] position;
            logic bad;
            enables = rc_user[4*lane +: 4];
            position = (lane >= 4 && upper_start ? upper_position : lower_position) + 3'(lane);
            bad = lane >= 4 && upper_start ? upper_bad : lower_bad;
            payload_words[lane] = (&enables) && !bad;
            payload_matches[lane] = enables == 0 || bad ||
                                    ((&enables) && rc_data[32*lane +: 32] ==
                                     (camera_mode ? camera_fence_word : (pattern ^ {29'b0, position})));
        end
    end

    always_ff @(posedge clk) begin
        if (reset || start) begin
            rc_open <= 0;
            compare_pipe <= 0;
            finish_pipe <= 0;
            error_pipe <= 0;
            packed_beats <= 0;
        end else begin
            compare_pipe <= rc_valid && busy;
            finish_pipe <= 0;
            error_pipe <= 0;
            if (rc_valid && busy) begin
                rc_open <= upper_start ? !upper_end : !lower_end;
                if (upper_start) begin
                    rc_saved_final <= upper_final;
                    rc_saved_bad <= upper_bad;
                    rc_position <= upper_position;
                    packed_beats <= packed_beats + 1'b1;
                end else if (lower_start) begin
                    rc_saved_final <= lower_final;
                    rc_saved_bad <= lower_bad;
                    rc_position <= lower_position;
                end
                finish_pipe <= {1'b0, (lower_end && lower_final)} +
                               {1'b0, (upper_end && upper_final)};
                error_pipe <= lower_bad || (upper_start && upper_bad) ||
                              rc_user[42] || (!rc_open && !lower_start);
                match_pipe <= payload_matches;
                count_pipe <= 4'($countones(payload_words));
            end
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            pattern <= 0;
            staging_addr <= 0;
            descriptor_valid <= 0;
            index <= 0;
            cycles <= 0;
            bytes <= 0;
            outstanding <= 0;
            received_dwords <= 0;
            done <= 0;
            error <= 0;
        end else begin
            if (csr_write && !busy) begin
                if (bar_word == 2)
                    pattern <= csr_data;
                if (bar_word >= 32 && bar_word < 96) begin
                    case (bar_word[1:0])
                        0: staging_addr[19:0] <= csr_data[31:12];
                        1: staging_addr[51:20] <= csr_data;
                        2: begin
                            descriptors[write_index] <= {csr_data[15:0], staging_addr};
                            descriptor_valid[write_index] <= 1;
                        end
                        default: ;
                    endcase
                end
            end
            if (start) begin
                state <= LOAD;
                done <= 0;
                error <= 0;
                cycles <= 0;
                bytes <= 0;
                received_dwords <= 0;
                outstanding <= 0;
                index <= 0;
                last_index <= csr_data[7:4];
                write_mode <= csr_data[1];
                camera_mode <= csr_data[1] && csr_data[2];
                camera_x <= 0;
                camera_y <= 0;
                write_size <= {1'b0, max_payload};
                read_size <= max_read_request > 3'd5 ? 3'd5 : max_read_request;
            end else if (busy) begin
                cycles <= cycles + 1'b1;
                if (camera_mode && ((header_fire && write_mode) || data_fire)) begin
                    if (next_camera_x == 12'd1920) begin
                        camera_x <= 0;
                        camera_y <= camera_y + 1'b1;
                    end else begin
                        camera_x <= next_camera_x[10:0];
                    end
                    if (header_fire)
                        camera_fence_word <= camera_pixels_low;
                end
                if (error_pipe || (compare_pipe && !(&match_pipe)) ||
                    ({1'b0, retired} > read_balance))
                    error <= 1;
                if (compare_pipe && !write_mode)
                    received_dwords <= received_dwords + {28'b0, count_pipe};
                if ({1'b0, retired} <= read_balance)
                    outstanding <= read_balance[6:0] - retired;
                case (state)
                    LOAD: begin
                        {pages, page} <= descriptor;
                        page_offset <= 0;
                        if (!descriptor_valid[index] || descriptor[67:52] == 0) begin
                            error <= 1;
                            state <= DRAIN;
                        end else begin
                            state <= REQUEST;
                        end
                    end
                    REQUEST: if (header_fire && write_mode) begin
                        if (write_size == 3'd3)
                            payload_left <= 8'd63;
                        else
                            payload_left <= (8'd8 << write_size) - 1'b1;
                        state <= PAYLOAD;
                    end
                    PAYLOAD: if (data_fire) begin
                        payload_left <= payload_left - 8'd2;
                    end
                    FENCE: if (fence_fire)
                        state <= DRAIN;
                    DRAIN: if (outstanding == 0 && finish_pipe == 0 && !compare_pipe && !error_pipe) begin
                        if ((!write_mode && received_dwords != {2'b0, bytes[31:2]}) ||
                            (camera_mode && (camera_y != 12'd2160 || camera_x != 0)))
                            error <= 1;
                        state <= IDLE;
                        done <= 1;
                    end
                    default: ;
                endcase
                if (end_chunk) begin
                    bytes <= bytes + {19'b0, chunk_bytes};
                    if (!next_offset[12]) begin
                        page_offset <= next_offset[11:0];
                        state <= REQUEST;
                    end else if (pages != 16'd1) begin
                        page_offset <= 0;
                        page <= page + 1'b1;
                        pages <= pages - 1'b1;
                        state <= REQUEST;
                    end else if (index != last_index) begin
                        index <= index + 1'b1;
                        state <= LOAD;
                    end else begin
                        // A non-posted read back from the last written packet
                        // drains preceding ordered posted writes before DONE.
                        state <= write_mode ? FENCE : DRAIN;
                    end
                end
            end
        end
    end
endmodule
