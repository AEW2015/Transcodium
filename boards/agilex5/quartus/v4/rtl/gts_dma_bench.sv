// SPDX-License-Identifier: MIT
// Native GTS inline format: PCIe header, metadata header, then payload.
// No payload RAM: deterministic writes and an eight-entry read scoreboard.
module gts_dma_bench #(
    parameter integer CLOCK_HZ = 250000000
) (
    input wire clk, rst, link_up,
    input wire shadow_valid,
    input wire [39:0] shadow_data,
    input wire credit_valid,
    input wire [18:0] credit_data,
    input wire [127:0] rx_data,
    input wire [15:0] rx_keep,
    input wire rx_valid, rx_last,
    output wire rx_ready,
    output reg [127:0] tx_data,
    output wire [15:0] tx_keep,
    output wire tx_valid, tx_last,
    input wire tx_ready,
    output reg busy, done, bad_data, bad_tlp
);
    localparam [2:0] R_HEADER=0, R_META=1, R_WRITE=2, R_CPL=3, R_DROP=4;
    localparam [1:0] T_IDLE=0, T_HEADER=1, T_META=2, T_DATA=3;
    localparam [1:0] O_WRITE=0, O_READ=1, O_FENCE=2, O_CPL=3;
    reg [2:0] rx_state;
    reg [1:0] tx_state, tx_op;
    reg [127:0] rx_header, tx_header;
    reg [31:0] tx_cpl_data;
    reg [63:0] read_base, write_base, ticks_cfg, window;
    reg [63:0] h2c_bytes, c2h_bytes;
    reg [3:0] packet_cfg;
    reg [2:0] tag_mask, mps, mrrs;
    reg bme, mse;
    reg [7:0] fault_code, owned;
    (* ramstyle = "logic" *) reg [13:0] tag_position [0:7];
    (* ramstyle = "logic" *) reg [8:0] tag_left [0:7];
    reg [13:0] read_position, write_position, tx_write_position;
    reg [8:0] read_size_dw, write_size_dw, tx_size_dw;
    reg [2:0] tx_tag, rx_tag;
    reg [4:0] tx_beat;
    reg [8:0] packet_left, after_packet;
    reg [13:0] expected_position;
    reg rx_fence, fence_pending, prefer_read;
    reg start_configuration_valid, run_armed;
    reg cpl_pending, cpl_has_data, tx_cpl_has_data;
    reg [127:0] cpl_header;
    reg [31:0] cpl_data;
    wire [7:0] fmt = rx_header[31:24];
    wire is_read = fmt == 8'h00 || fmt == 8'h20;
    wire is_write = fmt == 8'h40 || fmt == 8'h60;
    wire is_message = (fmt & 8'hb8) == 8'h30;
    wire [2:0] parsed_tag = rx_header[74:72];
    wire [7:0] full_tag = rx_header[79:72];
    wire [11:0] reg_addr = fmt[5] ? {rx_header[107:98],2'b0} : {rx_header[75:66],2'b0};
    wire [3:0] first_be = rx_header[35:32];
    wire [15:0] request_id = rx_header[63:48];
    wire [7:0] request_tag = rx_header[47:40];
    wire header_clean = rx_header[15:14] == 0 && rx_header[22:20] == 0 &&
                        rx_header[18] == 0 && rx_header[13:12] == 0;
    wire permitted = link_up && bme;
    wire running = busy && run_armed && window != 0 && permitted && !bad_data && !bad_tlp;
    wire [7:0] enabled_tags = 8'hff >> (7-tag_mask);
    wire [7:0] available_tags = ~owned & enabled_tags;
    reg [2:0] free_tag;
    integer j;
    always @* begin
        free_tag = 0;
        for (integer t=7;t>=0;t=t-1) if (available_tags[t]) free_tag = t[2:0];
    end
    wire [2:0] desired_read_log = packet_cfg[3:1];
    wire [2:0] read_log = desired_read_log < mrrs ? desired_read_log : mrrs;
    wire [8:0] requested_read_dw = 9'd32 << read_log;
    wire [8:0] requested_write_dw = packet_cfg[0] && mps != 0 ? 9'd64 : 9'd32;
    // Native BAR writes take at least three beats. Register the wide address
    // checks; even a back-to-back GO arrives after this register has settled.
    wire valid_start = permitted && mse && mps <= 5 && mrrs <= 5 && start_configuration_valid;

    wire write_credit_ok, read_credit_ok, cpl_credit_ok;
    wire take_credit = tx_valid && tx_ready && tx_state == T_HEADER;
    wire [1:0] credit_kind = tx_op == O_WRITE ? 2'd0 : tx_op == O_CPL ? 2'd2 : 2'd1;
    wire [6:0] used_units = tx_op == O_WRITE ? tx_size_dw[8:2] :
                           tx_op == O_CPL && tx_cpl_has_data ? 7'd1 : 7'd0;
    gts_tx_credits credits (
        .clk(clk), .rst(rst), .update_valid(credit_valid), .update_data(credit_data),
        .take(take_credit), .kind(credit_kind), .data_units(used_units),
        .write_ok(write_credit_ok), .read_ok(read_credit_ok), .completion_ok(cpl_credit_ok),
        .write_units(write_size_dw[8:2])
    );
    assign tx_valid = !rst && tx_state != T_IDLE;
    assign tx_last = (tx_state == T_META && (tx_op == O_READ || tx_op == O_FENCE ||
                      (tx_op == O_CPL && !tx_cpl_has_data))) ||
                     (tx_state == T_DATA && (tx_op == O_CPL ||
                      {2'b0,tx_beat,2'b0} + 9'd4 == tx_size_dw));
    assign tx_keep = tx_state == T_DATA && tx_op == O_CPL ? 16'h000f : 16'hffff;
    assign rx_ready = !rst && !(rx_state == R_META && is_read && cpl_pending);

    function automatic [31:0] pattern(input bit writing, input [13:0] position);
        pattern = (writing ? 32'h86948000 : 32'h56b30000) | {18'b0,position};
    endfunction
    function automatic [6:0] lower_addr(input [6:0] address, input [3:0] be);
        lower_addr = {address[6:2],2'b0} + (be[0] ? 7'd0 : be[1] ? 7'd1 : be[2] ? 7'd2 : 7'd3);
    endfunction
    function automatic [31:0] csr(input [11:0] addr);
        case (addr)
            'h00: csr = 32'h41474431;
            'h04: csr = {28'b0,bad_tlp,bad_data,done,busy};
            'h08: csr = h2c_bytes[31:0];
            'h0c: csr = c2h_bytes[31:0];
            'h10: csr = read_base[31:0];
            'h14: csr = read_base[63:32];
            'h18: csr = write_base[31:0];
            'h1c: csr = write_base[63:32];
            'h20: csr = ticks_cfg[31:0];
            'h28: csr = ticks_cfg[63:32];
            'h2c: csr = {28'b0,packet_cfg};
            'h30: csr = CLOCK_HZ;
            'h34: csr = h2c_bytes[63:32];
            'h38: csr = c2h_bytes[63:32];
            'h3c: csr = 32'h01080080; // ABI 1, eight read tags, native 128 bits
            'h40: csr = {24'b0,fault_code};
            'h44: csr = {24'b0,mrrs,mps,mse,bme};
            'h48: csr = {24'b0,owned};
            default: csr = 0;
        endcase
    endfunction
    task automatic fault(input [7:0] code);
        begin bad_tlp <= 1; if (!bad_tlp) fault_code <= code; end
    endtask
    reg [2:0] words;
    reg [15:0] expected_keep;
    always @* begin
        words = packet_left >= 4 ? 3'd4 : packet_left[2:0];
        case (words)
            1: expected_keep = 16'h000f;
            2: expected_keep = 16'h00ff;
            3: expected_keep = 16'h0fff;
            default: expected_keep = 16'hffff;
        endcase
        tx_data = 0;
        case (tx_state)
            T_HEADER: tx_data = tx_header;
            T_META: tx_data = 0; // PF0, no VF, no prefix, TC0, no relaxed ordering
            T_DATA: begin
                if (tx_op == O_CPL) tx_data = {96'b0,tx_cpl_data};
                else for (integer k=0;k<4;k=k+1)
                    tx_data[k*32+:32] = pattern(1,tx_write_position + {7'b0,tx_beat,2'b0} + 14'(k));
            end
            default: ;
        endcase
    end

    always @(posedge clk) begin
        if (rst) begin
            rx_state <= R_HEADER; tx_state <= T_IDLE;
            busy <= 0; done <= 0; bad_data <= 0; bad_tlp <= 0; fault_code <= 0;
            read_base <= 0; write_base <= 0; ticks_cfg <= 0; packet_cfg <= 0;
            bme <= 0; mse <= 0; mps <= 0; mrrs <= 0;
            window <= 0; owned <= 0; cpl_pending <= 0; fence_pending <= 0;
            h2c_bytes <= 0; c2h_bytes <= 0;
            read_size_dw <= 32; write_size_dw <= 32;
            read_position <= 0; write_position <= 0; tag_mask <= 0; prefer_read <= 1;
            start_configuration_valid <= 0;
            run_armed <= 0;
        end else begin
            start_configuration_valid <= ticks_cfg != 0 && desired_read_log <= 3 &&
                read_base != 0 && write_base != 0 && read_base != write_base &&
                {read_base[15:0],write_base[15:0]} == 0;
            if (shadow_valid && shadow_data[2:0] == 0 && !shadow_data[14]) begin
                bme <= shadow_data[20]; mse <= shadow_data[23];
                mps <= shadow_data[34:32]; mrrs <= shadow_data[37:35];
            end
            if (busy) begin
                run_armed <= 1;
                if (window != 0) window <= window - 1'b1;
                if (!permitted) fault(8'h02);
            end
            // One queued BAR completion always takes precedence over DMA.
            if (tx_state == T_IDLE) begin
                if (cpl_pending && cpl_credit_ok) begin
                    tx_op <= O_CPL; tx_header <= cpl_header; tx_cpl_data <= cpl_data;
                    tx_cpl_has_data <= cpl_has_data; cpl_pending <= 0; tx_state <= T_HEADER;
                end else if (running) begin
                    if ((|available_tags) && read_credit_ok && (prefer_read || !write_credit_ok)) begin
                        tx_op <= O_READ; tx_tag <= free_tag; tx_size_dw <= read_size_dw;
                        // DW0 starts in bits 31:0; 4DW address MSB precedes LSB.
                        tx_header[31:0] <= {8'h20,14'b0,10'(read_size_dw)};
                        tx_header[63:32] <= {16'b0,5'b0,free_tag,8'hff};
                        tx_header[95:64] <= read_base[63:32];
                        tx_header[127:96] <= {read_base[31:16],read_position,2'b0};
                        tx_state <= T_HEADER;
                    end else if (write_credit_ok) begin
                        tx_op <= O_WRITE; tx_size_dw <= write_size_dw; tx_write_position <= write_position;
                        tx_header[31:0] <= {8'h60,14'b0,10'(write_size_dw)};
                        tx_header[63:32] <= {24'b0,8'hff};
                        tx_header[95:64] <= write_base[63:32];
                        tx_header[127:96] <= {write_base[31:16],write_position,2'b0};
                        tx_state <= T_HEADER;
                    end
                end else if (busy && (window == 0 || bad_data) && owned == 0 && !fence_pending && !bad_tlp && permitted && rx_state == R_HEADER && read_credit_ok) begin
                    tx_op <= O_FENCE; tx_size_dw <= 1;
                    tx_header <= {write_base[31:0],write_base[63:32],16'b0,8'd8,8'h0f,32'h20000001};
                    tx_state <= T_HEADER;
                end
            end else if (tx_ready) begin
                case (tx_state)
                    T_HEADER: begin
                        tx_state <= T_META;
                        if (tx_op == O_READ) begin
                            owned[tx_tag] <= 1;
                            tag_position[tx_tag] <= read_position;
                            tag_left[tx_tag] <= tx_size_dw;
                            read_position <= read_position + {5'b0,tx_size_dw};
                            prefer_read <= 0;
                        end
                        if (tx_op == O_FENCE) fence_pending <= 1;
                    end
                    T_META: begin
                        tx_beat <= 0;
                        tx_state <= tx_last ? T_IDLE : T_DATA;
                    end
                    T_DATA: begin
                        if (tx_op == O_WRITE && window != 0) c2h_bytes <= c2h_bytes + 64'd16;
                        if (tx_last) begin
                            tx_state <= T_IDLE;
                            if (tx_op == O_WRITE) begin
                                write_position <= write_position + {5'b0,tx_size_dw};
                                prefer_read <= 1;
                            end
                        end else tx_beat <= tx_beat + 1'b1;
                    end
                    default: ;
                endcase
            end

            if (rx_valid && rx_ready) begin
                case (rx_state)
                    R_HEADER: begin
                        rx_header <= rx_data;
                        if (rx_keep != 16'hffff || rx_last) begin fault(8'h10); rx_state <= rx_last ? R_HEADER : R_DROP; end
                        else rx_state <= R_META;
                    end
                    R_META: begin
                        if (rx_keep != 16'hffff || !header_clean || rx_data[46] || rx_data[34:32] != 0 || rx_data[29]) begin
                            fault(8'h11); rx_state <= rx_last ? R_HEADER : R_DROP;
                        end else if (fmt == 8'h4a) begin
                            rx_fence <= full_tag == 8;
                            rx_tag <= parsed_tag;
                            packet_left <= rx_header[8:0];
                            if (rx_last || rx_header[23] || rx_header[19] || rx_header[47:44] != 0 || rx_header[9:0] == 0 || rx_header[9] ||
                                (full_tag == 8 ? (!fence_pending || rx_header[9:0] != 1 || rx_header[43:32] != 4 || rx_header[70:64] != 0) :
                                (full_tag[7:3] != 0 || !owned[parsed_tag] || rx_header[8:0] > tag_left[parsed_tag] ||
                                 rx_header[43:32] != {1'b0,tag_left[parsed_tag],2'b0} ||
                                 rx_header[70:64] != {tag_position[parsed_tag][4:0],2'b0}))) begin
                                fault(8'h12); rx_state <= rx_last ? R_HEADER : R_DROP;
                            end else begin
                                expected_position <= full_tag == 8 ? 14'b0 : tag_position[parsed_tag];
                                after_packet <= full_tag == 8 ? 9'b0 : tag_left[parsed_tag] - rx_header[8:0];
                                rx_state <= R_CPL;
                            end
                        end else if (is_read) begin
                            cpl_pending <= 1;
                            cpl_has_data <= rx_data[50:47] == 0 && mse && rx_header[9:0] == 1 && first_be != 0 && rx_last;
                            cpl_header <= 0;
                            cpl_header[31:0] <= rx_data[50:47] == 0 && mse && rx_header[9:0] == 1 && first_be != 0 && rx_last ? 32'h4a000001 : 32'h0a000000;
                            // Preserve all ten requester tag bits in BAR completions.
                            cpl_header[23] <= rx_header[23];
                            cpl_header[19] <= rx_header[19];
                            cpl_header[63:32] <= {16'b0,
                                (rx_data[50:47] == 0 && mse && rx_header[9:0] == 1 && first_be != 0 && rx_last ? 3'b000 : 3'b001),
                                1'b0,8'b0,4'($countones(first_be))};
                            cpl_header[95:64] <= {request_id,request_tag,1'b0,lower_addr(reg_addr[6:0],first_be)};
                            cpl_data <= csr(reg_addr);
                            rx_state <= rx_last ? R_HEADER : R_DROP;
                        end else if (is_write && rx_data[50:47] == 0 && mse && rx_header[9:0] == 1 && !rx_last) rx_state <= R_WRITE;
                        else begin
                            // Standard PCIe messages (for example Set_Slot_Power_Limit)
                            // need no benchmark response. Drain their payload.
                            if (!is_write && !is_message) fault(8'h13);
                            rx_state <= rx_last ? R_HEADER : R_DROP;
                        end
                    end
                    R_WRITE: begin
                        if (rx_keep != 16'h000f || !rx_last) fault(8'h14);
                        else if (!busy) begin
                            for (j=0;j<4;j=j+1) if (first_be[j]) begin
                                case (reg_addr)
                                    'h10: read_base[j*8+:8] <= rx_data[j*8+:8];
                                    'h14: read_base[32+j*8+:8] <= rx_data[j*8+:8];
                                    'h18: write_base[j*8+:8] <= rx_data[j*8+:8];
                                    'h1c: write_base[32+j*8+:8] <= rx_data[j*8+:8];
                                    'h20: ticks_cfg[j*8+:8] <= rx_data[j*8+:8];
                                    'h28: ticks_cfg[32+j*8+:8] <= rx_data[j*8+:8];
                                    default: ;
                                endcase
                            end
                            if (reg_addr == 'h2c && first_be[0]) packet_cfg <= rx_data[3:0];
                            if (reg_addr == 'h24 && first_be[0] && rx_data[0] && !bad_tlp) begin
                                if (!valid_start || !(rx_data[6:4] == 0 || rx_data[6:4] == 1 || rx_data[6:4] == 3 || rx_data[6:4] == 7)) fault(8'h01);
                                else begin
                                    busy <= 1; done <= 0; bad_data <= 0; window <= ticks_cfg;
                                    // Let registered credit availability observe the
                                    // newly latched payload size before selection.
                                    run_armed <= 0;
                                    tag_mask <= rx_data[6:4]; owned <= 0; fence_pending <= 0;
                                    h2c_bytes <= 0; c2h_bytes <= 0; prefer_read <= 1;
                                    read_position <= 0; write_position <= 0;
                                    read_size_dw <= requested_read_dw; write_size_dw <= requested_write_dw;
                                end
                            end
                        end
                        rx_state <= rx_last ? R_HEADER : R_DROP;
                    end
                    R_CPL: begin
                        if (rx_keep != expected_keep || rx_last != (packet_left <= 4)) begin
                            fault(8'h15); rx_state <= rx_last ? R_HEADER : R_DROP;
                        end else begin
                            for (j=0;j<4;j=j+1) if (j < words)
                                if (rx_data[j*32+:32] != pattern(rx_fence,expected_position+14'(j))) bad_data <= 1;
                            if (!rx_fence && window != 0) h2c_bytes <= h2c_bytes + {59'b0,words,2'b0};
                            expected_position <= expected_position + {11'b0,words};
                            packet_left <= packet_left - {6'b0,words};
                            if (rx_last) begin
                                rx_state <= R_HEADER;
                                if (rx_fence) begin fence_pending <= 0; busy <= 0; done <= 1; end
                                else begin
                                    tag_left[rx_tag] <= after_packet;
                                    tag_position[rx_tag] <= expected_position + {11'b0,words};
                                    if (after_packet == 0) owned[rx_tag] <= 0;
                                end
                            end
                        end
                    end
                    default: if (rx_last) rx_state <= R_HEADER;
                endcase
            end
        end
    end
endmodule
