`define CENTER_DP13
`define SWITCH13
`define DIST10
`define SYNTHESIS
`define PIPE13
`define PRIMITIVE13
// Native x1 TLP requester. Both rings are 1 MiB, aligned, and below 4 GiB.
module dma_bench (
    input  wire        clk, rst_n, credit_reset_n,
    input  wire        bar_write,
    input  wire [9:0]  bar_addr,
    input  wire [31:0] bar_write_data,
    output reg  [31:0] bar_read_data,
    input  wire        credit_init, credit_return,
    input  wire [11:0] credit_nh,
    input  wire        rx_valid, rx_sop, rx_eop, rx_bad,
    input  wire [31:0] rx_data,
    input  wire        tx_ready,
    output wire        tx_valid, tx_sop, tx_eop,
    output reg  [31:0] tx_data,
    output wire [3:0]  tx_parity
);
    localparam [31:0] C2H_PATTERN = 32'h2468ace0, H2C_PATTERN = 32'h13579bdf;
    localparam [2:0] IDLE = 0, RUN = 1, DRAIN = 2, FENCE = 3, DONE = 4, START = 5;
    reg [2:0] run_state;
    wire busy = run_state == RUN || run_state == DRAIN || run_state == FENCE || run_state == START;
    reg [11:0] c2h_page, h2c_page;
    reg c2h_aligned, h2c_aligned;
    reg [31:0] duration;
    wire [31:0] c2h_base = {c2h_page, 20'b0};
    reg bar_write_q, start_command, abort_command;
    reg [3:0] bar_addr_q;
    reg [31:0] bar_data_q;
    always @(posedge clk) begin
        bar_write_q <= rst_n && bar_write && bar_addr[9:4] == 0;
        start_command <= rst_n && bar_write && bar_addr == 8 && bar_write_data[0];
        abort_command <= rst_n && bar_write && bar_addr == 8 && bar_write_data[1];
        bar_addr_q <= bar_addr[3:0];
        bar_data_q <= bar_write_data;
    end
    reg [15:0] requester;
    reg [7:0] enabled_tags;
    reg write_large;
    reg [1:0] read_size;
    wire [31:0] remaining, c2h_words, h2c_words;
    reg last_cycle;
    reg [3:0] errors;
    reg wrote_data;

    localparam [2:0] TX_IDLE = 0, TX_H0 = 1, TX_H1 = 2, TX_H2 = 3, TX_PAYLOAD = 4;
    reg [2:0] tx_state;
    reg tx_write;
    reg [3:0] tx_tag;
    reg [8:0] tx_length;
    reg [17:0] write_offset, read_offset;
    reg write_low_wrap;
    reg [11:0] credits, credit_nh_q;
    reg credit_init_q, credit_return_q;
    always @(posedge clk) begin
        credit_init_q <= credit_reset_n && credit_init;
        credit_return_q <= credit_reset_n && credit_return;
        credit_nh_q <= credit_nh;
    end

    reg [7:0] active;
    reg [12:0] tag_base [0:7];
    reg [7:0] tag_left [0:7];
    wire [7:0] free_tags = enabled_tags & ~active;
    wire free_tag = |free_tags;
    reg [2:0] available_tag;
    always @* begin
        available_tag = 0;
        for (integer tag = 7; tag >= 0; tag = tag - 1)
            if (free_tags[tag]) available_tag = tag[2:0];
    end

    wire schedule = tx_state == TX_IDLE;
    wire can_read = run_state == RUN && free_tag && credit_available;
    wire can_fence = run_state == DRAIN && active == 0 && credit_available;
    wire issue_read = schedule && can_read;
    wire issue_fence = schedule && can_fence;
    wire issue_write = schedule && run_state == RUN && !can_read;
    wire [8:0] read_words = 9'd32 << read_size;
    wire [17:0] next_read = read_offset + {9'b0, read_words};
    assign tx_valid = tx_state != TX_IDLE;
    assign tx_sop = tx_state == TX_H0;
    assign tx_eop = (tx_state == TX_H2 && !tx_write) ||
                    (tx_state == TX_PAYLOAD && tx_length == 9'd1);

    function [31:0] swap_bytes(input [31:0] word);
        swap_bytes = {word[7:0], word[15:8], word[23:16], word[31:24]};
    endfunction
    wire [31:0] packet_address = tx_write ? {c2h_page, write_offset, 2'b00} :
                                 tx_tag == 8 ? c2h_base : {h2c_page, read_offset, 2'b00};
    always @* begin
        case (tx_state)
            TX_H0: tx_data = {tx_length[7:0], 7'b0, tx_length[8], 8'b0,
                              tx_write ? 8'h40 : 8'h00};
            TX_H1: tx_data = {tx_tag == 4'd8 ? 8'h0f : 8'hff, 4'b0, tx_tag,
                              requester[7:0], requester[15:8]};
            TX_H2: tx_data = swap_bytes(packet_address);
            TX_PAYLOAD: tx_data = C2H_PATTERN ^ {14'b0, write_offset};
            default: tx_data = 0;
        endcase
    end
    for (genvar byte_index = 0; byte_index < 4; byte_index = byte_index + 1)
        assign tx_parity[byte_index] = ^tx_data[byte_index*8+:8];

    // Capture the hard-IP receive bus without throttling completion payloads.
    reg rx_valid_q, rx_sop_q, rx_eop_q, rx_bad_q;
    reg [31:0] rx_word, first_word;
    reg first_valid, first_sop, first_eop, first_bad;
    reg tag_active_q, requester_match, rx_tag_normal, rx_tag_fence, fence_word_matches;
    reg [12:0] tag_base_q;
    reg [7:0] tag_left_q;
    always @(posedge clk) begin
        first_valid <= rst_n && rx_valid;
        {first_sop, first_eop, first_bad, first_word} <= {rx_sop, rx_eop, rx_bad, rx_data};
        rx_valid_q <= rst_n && first_valid;
        {rx_sop_q, rx_eop_q, rx_bad_q, rx_word} <=
            {first_sop, first_eop, first_bad, first_word};
        {tag_active_q, tag_base_q, tag_left_q} <=
            {active[first_word[18:16]], tag_base[first_word[18:16]], tag_left[first_word[18:16]]};
        requester_match <= first_word[15:0] == {requester[7:0], requester[15:8]};
        rx_tag_normal <= first_word[23:19] == 0;
        rx_tag_fence <= first_word[23:16] == 8;
        fence_word_matches <= first_word == C2H_PATTERN;
    end
    localparam [2:0] RX_H0 = 0, RX_H1 = 1, RX_H2 = 2, RX_DATA = 3, RX_SKIP = 4;
    reg [2:0] rx_state;
    reg header_bad;
    reg [9:0] cpl_length, cpl_left;
    reg [7:0] byte_count_words_m1;
    reg invalid_byte_count, fence_byte_count_ok, cpl_length_one, cpl_length_zero;
    reg [2:0] cpl_tag;
    reg cpl_fence;
    reg fence_done, fence_error;
    wire fence_header_error = header_bad || rx_bad_q || !requester_match || rx_eop_q ||
                              !cpl_length_one || !fence_byte_count_ok || rx_word[30:24] != 0;
    wire fence_header_done = rx_valid_q && rx_state == RX_H2 &&
                             rx_tag_fence && run_state == FENCE && fence_header_error;
    reg [17:0] cpl_offset;
    reg [7:0] cpl_request_m1;
    reg cpl_left_one, cpl_request_zero;
    reg completion_commit, completion_retires, clear_bad_tag;
    reg [2:0] completed_tag, bad_tag;
    wire [2:0] rx_tag_index = rx_word[18:16];
    wire [7:0] final_word = read_words[7:0] - 1'b1;
    // The request length is a power of two. Within its aligned region,
    // progress is the complement of (remaining words - 1).
    wire [7:0] tag_progress = final_word ^ tag_left_q;
    reg write_tag_state;
    always @(posedge clk) write_tag_state <= rst_n && issue_read;
    wire [17:0] tag_offset = {tag_base_q, 5'b0} | {10'b0, tag_progress};
    wire [11:0] header_bytes = {rx_word[19:16], rx_word[31:24]};
    wire data_beat = rx_valid_q && rx_state == RX_DATA;
    wire [31:0] expected_data = H2C_PATTERN ^ {14'b0, cpl_offset};
    reg h2c_check_valid, h2c_bad_ecrc;
    reg [3:0] h2c_byte_mismatch;
    wire [31:0] differing_bits = rx_word ^ expected_data;
    for (genvar byte_index = 0; byte_index < 4; byte_index = byte_index + 1)
        always @(posedge clk)
            h2c_byte_mismatch[byte_index] <= |differing_bits[byte_index*8+:8];
    wire finish_cpl = data_beat && rx_eop_q && cpl_left_one;
    wire fence_payload_done = data_beat && cpl_fence && (rx_eop_q || cpl_left_one);
    wire h2c_header_error = header_bad || rx_bad_q || !requester_match || rx_eop_q ||
                            cpl_length_zero || invalid_byte_count ||
                            byte_count_words_m1 != tag_left_q ||
                            rx_word[30:24] != {tag_offset[4:0], 2'b00};
    wire corrupt_tag_eop = rx_valid_q && rx_state == RX_H2 && rx_tag_normal &&
                           tag_active_q && requester_match && rx_eop_q;
    wire protocol_error_now = rx_valid_q &&
        ((rx_state == RX_H1 && rx_eop_q) ||
         (rx_state == RX_H2 && !(rx_tag_fence && run_state == FENCE) &&
          (!rx_tag_normal || !tag_active_q || h2c_header_error)) ||
         (rx_state == RX_DATA && !cpl_fence && (rx_eop_q || cpl_left_one || cpl_request_zero) &&
          !finish_cpl));
    reg protocol_error;
    always @(posedge clk) begin
        h2c_check_valid <= rst_n && data_beat && !cpl_fence;
        h2c_bad_ecrc <= rx_bad_q;
        fence_done <= rst_n && (fence_header_done || fence_payload_done);
        fence_error <= fence_header_done ||
                       (fence_payload_done && (!finish_cpl || (wrote_data && (rx_bad_q || !fence_word_matches))));
        protocol_error <= rst_n && protocol_error_now;
        completion_commit <= rst_n && finish_cpl && !cpl_fence;
        completion_retires <= cpl_request_zero;
        completed_tag <= cpl_tag;
        clear_bad_tag <= rst_n && corrupt_tag_eop;
        bad_tag <= rx_tag_index;
    end
    wire cfg_valid = c2h_aligned && h2c_aligned &&
                     c2h_page != h2c_page && c2h_page != 0 && h2c_page != 0 &&
                     duration != 0 && duration <= 32'd2500000000 &&
                     |enabled_tags;
    reg config_good;
    always @(posedge clk) config_good <= cfg_valid;

    wire load_counters = !rst_n || run_state == START;
    wire measure = run_state == RUN;
    dma_counter #(.DOWN(1)) timer (
        .clk(clk), .load(load_counters), .step(measure),
        .initial_value(rst_n ? duration : 32'b0), .value(remaining)
    );
    dma_counter c2h_counter (
        .clk(clk), .load(load_counters), .step(measure && tx_state == TX_PAYLOAD && tx_ready),
        .initial_value(32'b0), .value(c2h_words)
    );
    dma_counter h2c_counter (
        .clk(clk), .load(load_counters), .step(measure && data_beat && !cpl_fence),
        .initial_value(32'b0), .value(h2c_words)
    );
    always @(posedge clk) begin
        if (!rst_n) last_cycle <= 0;
        else if (run_state == START) last_cycle <= duration == 1;
        else if (measure) last_cycle <= remaining == 2;
    end

    always @* begin
        case (bar_addr)
            0:  bar_read_data = 32'h444d4131; // DMA1
            1:  bar_read_data = {24'b0, errors, 2'b0, run_state == DONE, busy};
            6:  bar_read_data = c2h_words;
            7:  bar_read_data = h2c_words;
            default: bar_read_data = 0;
        endcase
    end

    // The credit initialization pulse can precede the registered link-up
    // used to release the application reset.
    reg spend_credit, credit_available;
    always @(posedge clk)
        credit_available <= credit_reset_n && credits != 0;
    always @(posedge clk) begin
        // A request takes three header beats before the next scheduling slot.
        spend_credit <= credit_reset_n && (issue_read || issue_fence);
        if (!credit_reset_n) credits <= 0;
        else if (credit_init_q) credits <= credit_nh_q;
        else if (credit_return_q || spend_credit)
            credits <= credits + (credit_return_q ? credit_nh_q : 12'd0) -
                       {11'b0, spend_credit};
    end

    always @(posedge clk) begin
        if (!rst_n) begin
            run_state <= IDLE;
            tx_state <= TX_IDLE;
            rx_state <= RX_H0;
            active <= 0;
            errors <= 0;
            wrote_data <= 0;
            write_offset <= 0;
            write_low_wrap <= 0;
            read_offset <= 0;
            c2h_page <= 0;
            h2c_page <= 0;
            c2h_aligned <= 0;
            h2c_aligned <= 0;
            duration <= 0;
            requester <= 0;
            enabled_tags <= 0;
            write_large <= 0;
            read_size <= 0;
        end else begin
            if (bar_write_q && !busy) begin
                case (bar_addr_q)
                    2: {c2h_page, c2h_aligned} <= {bar_data_q[31:20], bar_data_q[19:0] == 0};
                    3: {h2c_page, h2c_aligned} <= {bar_data_q[31:20], bar_data_q[19:0] == 0};
                    4: duration <= bar_data_q;
                    5: begin
                        {requester, read_size, write_large} <= {bar_data_q[31:16], bar_data_q[2:0]};
                        case (bar_data_q[6:3])
                            1: enabled_tags <= 8'h01;
                            2: enabled_tags <= 8'h03;
                            4: enabled_tags <= 8'h0f;
                            8: enabled_tags <= 8'hff;
                            default: enabled_tags <= 0;
                        endcase
                    end
                    default: ;
                endcase
            end
            if (!busy && start_command)
                run_state <= START;
            if (run_state == START) begin
                errors <= config_good ? 4'b0 : 4'b1000;
                write_offset <= 0;
                write_low_wrap <= 0;
                read_offset <= 0;
                wrote_data <= 0;
                run_state <= config_good ? RUN : DONE;
            end
            if (run_state == RUN) begin
                if (last_cycle || abort_command) begin
                    run_state <= DRAIN;
                    if (!last_cycle) errors[3] <= 1;
                end
            end

            if (schedule)
                tx_tag <= can_fence ? 4'd8 : can_read ? {1'b0, available_tag} : 4'd0;

            if (issue_read || issue_write || issue_fence) begin
                tx_state <= TX_H0;
                tx_write <= issue_write;
                if (issue_read) begin
                    tx_length <= read_words;
                end else if (issue_fence) begin
                    tx_length <= 1;
                    run_state <= FENCE;
                end else begin
                    tx_length <= write_large ? 9'd64 : 9'd32;
                end
            end else if (tx_valid && tx_ready) begin
                case (tx_state)
                    TX_H0: tx_state <= TX_H1;
                    TX_H1: tx_state <= TX_H2;
                    TX_H2: begin
                        tx_state <= tx_write ? TX_PAYLOAD : TX_IDLE;
                        if (!tx_write && tx_tag < 8) read_offset <= next_read;
                    end
                    TX_PAYLOAD: begin
                        wrote_data <= 1;
                        write_offset[5:0] <= write_offset[5:0] + 1'b1;
                        write_low_wrap <= write_offset[5:0] == 6'd62;
                        if (write_low_wrap)
                            write_offset[17:6] <= write_offset[17:6] + 1'b1;
                        tx_length <= tx_length - 1'b1;
                        if (tx_eop) tx_state <= TX_IDLE;
                    end
                    default: ;
                endcase
            end

            if (fence_done) begin
                run_state <= DONE;
                if (fence_error) errors[2] <= 1;
            end

            if (write_tag_state) begin
                active[tx_tag[2:0]] <= 1;
                tag_base[tx_tag[2:0]] <= read_offset[17:5];
                tag_left[tx_tag[2:0]] <= final_word;
            end

            if (h2c_check_valid && (h2c_bad_ecrc || (|h2c_byte_mismatch))) errors[1] <= 1;
            if (protocol_error) errors[0] <= 1;
            if (clear_bad_tag) active[bad_tag] <= 0;
            if (completion_commit) begin
                tag_left[completed_tag] <= cpl_request_m1;
                if (completion_retires) active[completed_tag] <= 0;
            end

            if (rx_valid_q) begin
                case (rx_state)
                    RX_H0: if (rx_sop_q && !rx_eop_q) begin
                        header_bad <= rx_bad_q || rx_word[7:0] != 8'h4a || |rx_word[23:22];
                        cpl_length <= {rx_word[17:16], rx_word[31:24]};
                        cpl_length_one <= {rx_word[17:16], rx_word[31:24]} == 1;
                        cpl_length_zero <= {rx_word[17:16], rx_word[31:24]} == 0;
                        rx_state <= RX_H1;
                    end
                    RX_H1: begin
                        header_bad <= header_bad || rx_bad_q || |rx_word[23:20];
                        byte_count_words_m1 <= header_bytes[9:2] - 1'b1;
                        fence_byte_count_ok <= header_bytes == 4;
                        invalid_byte_count <= header_bytes == 0 || header_bytes > 1024 ||
                                              header_bytes[1:0] != 0;
                        rx_state <= rx_eop_q ? RX_H0 : RX_H2;
                    end
                    RX_H2: begin
                        cpl_tag <= rx_tag_index;
                        cpl_fence <= rx_tag_fence;
                        cpl_left <= cpl_length;
                        cpl_left_one <= cpl_length_one;
                        if (rx_tag_fence && run_state == FENCE) begin
                            rx_state <= fence_header_error ? (rx_eop_q ? RX_H0 : RX_SKIP) : RX_DATA;
                        end else if (rx_tag_normal && tag_active_q) begin
                            cpl_offset <= tag_offset;
                            cpl_request_m1 <= tag_left_q;
                            cpl_request_zero <= tag_left_q == 0;
                            rx_state <= h2c_header_error ? (rx_eop_q ? RX_H0 : RX_SKIP) : RX_DATA;
                        end else rx_state <= rx_eop_q ? RX_H0 : RX_SKIP;
                    end
                    RX_DATA: begin
                        // The aligned request cannot cross a 256-word region.
                        cpl_offset[7:0] <= cpl_offset[7:0] + 1'b1;
                        cpl_left <= cpl_left - 1'b1;
                        cpl_left_one <= cpl_left == 2;
                        cpl_request_m1 <= cpl_request_m1 - 1'b1;
                        cpl_request_zero <= cpl_request_m1 == 1;
                        if (rx_eop_q || cpl_left_one || (!cpl_fence && cpl_request_zero))
                            rx_state <= rx_eop_q ? RX_H0 : RX_SKIP;
                    end
                    RX_SKIP: if (rx_eop_q) rx_state <= RX_H0;
                    default: rx_state <= RX_H0;
                endcase
            end
        end
    end
endmodule


// Each byte uses its own carry chain. Registered wrap predicates feed the
// higher bytes without putting the full counter on one arithmetic path.
module dma_counter #(parameter integer DOWN = 0) (
    input  wire        clk, load, step,
    input  wire [31:0] initial_value,
    output reg  [31:0] value
);
    for (genvar byte_index = 0; byte_index < 4; byte_index = byte_index + 1) begin : bytes
        wire enable;
        if (byte_index == 0) begin : low_byte
            assign enable = step;
        end else begin : high_byte
            localparam integer LOWER_BITS = 8 * byte_index;
            localparam [LOWER_BITS-1:0] WRAP = DOWN ? 0 : {LOWER_BITS{1'b1}};
            localparam [LOWER_BITS-1:0] BEFORE_WRAP = DOWN ? WRAP + 1'b1 : WRAP - 1'b1;
            reg lower_wrap;
            always @(posedge clk) begin
                if (load) lower_wrap <= initial_value[LOWER_BITS-1:0] == WRAP;
                else if (step) lower_wrap <= value[LOWER_BITS-1:0] == BEFORE_WRAP;
            end
            assign enable = step && lower_wrap;
        end
        always @(posedge clk) begin
            if (load)
                value[8*byte_index+:8] <= initial_value[8*byte_index+:8];
            else if (enable)
                value[8*byte_index+:8] <= DOWN ? value[8*byte_index+:8] - 1'b1 :
                                                  value[8*byte_index+:8] + 1'b1;
        end
    end
endmodule
