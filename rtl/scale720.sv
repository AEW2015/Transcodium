`timescale 1ns/1ps
// Separable [2,1]/3 and [1,2]/3 luma area resampling. Repeat the
// source coordinate pattern per superblock. The RAM holds weighted sums
// in a 128-row ring and the worker reads only completed stripes.
module scale720 (
    input logic clk, reset, accept,
    input logic [1:0] pixel_plane,
    input logic [6:0] pixel_word,
    input logic [31:0] pixel_data,
    output logic ready, available,
    input logic start,
    input logic [1:0] plane,
    input logic [10:0] block_x, block_y,
    output logic row_valid,
    output logic [127:0] pixels
);
    // Constant tables separate the superblock bases from the local phases.
    function automatic logic [511:0] make_x_bases();
        logic [511:0] entries;
        for (int n=0; n<32; n++)
            entries[16*n+:16] = {9'(2*((16*n)/3)),7'((8*n)/3)};
        return entries;
    endfunction
    function automatic logic [383:0] make_y_bases();
        logic [383:0] entries;
        for (int n=0; n<32; n++)
            entries[12*n+:12] = {7'((2*((64*n)/3))%128),5'(((8*n)/3)%11)};
        return entries;
    endfunction
    function automatic logic [527:0] make_div3();
        logic [527:0] entries;
        for (int n=0; n<66; n++)
            entries[8*n+:8] = {6'(n/3),2'(n%3)};
        return entries;
    endfunction
    function automatic logic [1023:0] make_read_bases();
        logic [1023:0] entries;
        int row;
        for (int n=0; n<64; n++) begin
            row = n*16 < 720 ? n*16 : 719;
            entries[16*n+:16] = 16'((row%128)*320);
        end
        return entries;
    endfunction
    localparam logic [511:0] X_BASE = make_x_bases();
    localparam logic [383:0] Y_BASE = make_y_bases();
    localparam logic [527:0] DIV3 = make_div3();
    localparam logic [1023:0] READ_BASE = make_read_bases();

    logic [4:0] sb_x, sb_y;
    logic [1:0] phase_x, phase_y;
    logic [3:0] sub;
    logic [3:0] reserved, written, consumed;
    logic [3:0] publish [0:4];
    logic reading, duplicate;
    // At source-band boundaries the output high water marks are 43,
    // 86 and 128 rows per three bands. Input may be one complete stripe
    // ahead except in phase 1, where another band could touch row 149.
    // A final partial stripe publishes its edge-replicated tail as well.
    wire room = reserved == consumed ||
                (phase_y != 1 && reserved == consumed + 4'd1);
    assign ready = !reading && !duplicate && room;
    assign available = written != consumed;
    wire source_luma = pixel_plane == 0;
    wire [3:0] local_luma_x = {sub[2],sub[0],pixel_word[1:0]};
    wire [5:0] local_luma_y = {sub[3],sub[1],pixel_word[5:2]};
    wire [2:0] local_chroma_x = {sub[2],sub[0],pixel_word[0]};
    wire [4:0] local_chroma_y = {sub[3],sub[1],pixel_word[3:1]};
    wire [1:0] chroma_phase_x = phase_x==0 ? 2'd0 : 2'd3-phase_x;
    wire [1:0] chroma_phase_y = phase_y==0 ? 2'd0 : 2'd3-phase_y;
    wire [6:0] local_x = source_luma ? 7'(local_luma_x)+7'(phase_x) :
                                                      7'(local_chroma_x)+7'(chroma_phase_x);
    wire [6:0] local_y = source_luma ? 7'(local_luma_y)+7'(phase_y) :
                                           7'(local_chroma_y[4:2])+7'(chroma_phase_y);
    wire [7:0] split_x = DIV3[8*local_x+:8];
    wire [7:0] split_y = DIV3[8*local_y+:8];
    wire [15:0] coarse_x = X_BASE[16*sb_x+:16];
    wire [11:0] coarse_y = Y_BASE[12*sb_y+:12];
    wire visible = sb_y!=16 || (source_luma ? local_luma_y<56 : local_chroma_y<28);
    wire sb_end = pixel_word==95 && (&sub);
    wire sb_row_end = sb_end && sb_x==29;
    wire [3:0] stripes = sb_y==16 ? 4'd2 : phase_y!=0 ? 4'd1 : 4'd0;

    logic stage_valid, stage_luma, second_row;
    logic [1:0] stage_plane;
    logic [1:0] stage_x_rem, stage_y_rem;
    logic [5:0] stage_x_quotient, stage_y_quotient;
    logic [15:0] stage_x_base;
    logic [11:0] stage_y_base;
    logic stage_chroma_row_start;
    logic [31:0] stage_data;
    always_ff @(posedge clk) begin
        if (reset) begin
            sb_x <= 0;
            sb_y <= 0;
            sub <= 0;
            phase_x <= 0;
            phase_y <= 0;
            reserved <= 0;
            written <= 0;
            for (int n=0; n<5; n++) publish[n] <= 0;
            stage_valid <= 0;
            duplicate <= 0;
            second_row <= 0;
        end else begin
            if (accept && pixel_word==95) sub <= sub + 1'b1;
            if (accept && sb_end) begin
                sb_x <= sb_row_end ? 0 : sb_x + 1'b1;
                phase_x <= sb_row_end || phase_x==2 ? 0 : phase_x+1'b1;
            end
            if (accept && sb_row_end) begin
                sb_y <= sb_y + 1'b1;
                phase_y <= phase_y==2 ? 0 : phase_y+1'b1;
            end
            publish[0] <= accept && sb_row_end ? stripes : 0;
            for (int n=1; n<5; n++) publish[n] <= publish[n-1];
            reserved <= reserved + (accept && sb_row_end ? stripes : 4'd0);
            written <= written + publish[4];
            stage_valid <= duplicate || (accept && visible);
            second_row <= duplicate;
            duplicate <= accept && source_luma && split_y[1:0]==1 && visible;
            if (accept) begin
                stage_luma <= source_luma;
                stage_plane <= pixel_plane;
                stage_data <= pixel_data;
                stage_x_rem <= split_x[1:0];
                stage_y_rem <= split_y[1:0];
                stage_x_quotient <= split_x[7:2];
                stage_y_quotient <= split_y[7:2];
                stage_x_base <= coarse_x;
                stage_y_base <= coarse_y;
                stage_chroma_row_start <= local_chroma_y[1:0]==0;
            end
        end
    end

    wire [9:0] a = 10'(stage_data[7:0]), b = 10'(stage_data[15:8]);
    wire [9:0] c = 10'(stage_data[23:16]), d = 10'(stage_data[31:24]);
    logic [9:0] horizontal [0:3];
    logic [3:0] active, x_fresh;
    always_comb begin
        case (stage_x_rem)
            0: begin
                horizontal[0]=2*a+b; horizontal[1]=b+2*c; horizontal[2]=2*d;
                horizontal[3]=0;
                active=4'b0111; x_fresh=4'b0111;
            end
            1: begin
                horizontal[0]=a; horizontal[1]=a+2*b; horizontal[2]=2*c+d;
                horizontal[3]=d;
                active=4'b1111; x_fresh=4'b1110;
            end
            default: begin
                horizontal[0]=2*a; horizontal[1]=2*b+c; horizontal[2]=c+2*d;
                horizontal[3]=0;
                active=4'b0111; x_fresh=4'b0110;
            end
        endcase
    end

    wire [7:0] luma_y_raw = 8'(stage_y_base[11:5]) + (8'(stage_y_quotient)<<1)
                            + 8'(stage_y_rem==2 || second_row);
    wire [4:0] chroma_y_raw = stage_y_base[4:0] + 5'(stage_y_quotient);
    logic calc_luma, calc_chroma, calc_v;
    logic [8:0] calc_x;
    logic [7:0] calc_ly;
    logic [4:0] calc_cy;
    logic [6:0] calc_cx;
    logic [3:0] calc_active, calc_fresh;
    logic [11:0] calc_weights [0:3];
    logic calc_c_fresh;
    logic [9:0] calc_c_weight;
    always_ff @(posedge clk) begin
        calc_luma <= !reset && stage_valid && stage_luma;
        calc_chroma <= !reset && stage_valid && !stage_luma;
        calc_x <= stage_x_base[15:7]+(9'(stage_x_quotient)<<1)+9'(stage_x_rem==2);
        calc_cx <= stage_x_base[6:0]+7'(stage_x_quotient);
        calc_ly <= luma_y_raw;
        calc_cy <= chroma_y_raw;
        calc_v <= stage_plane==2;
        calc_c_fresh <= stage_x_rem==0 && stage_y_rem==0 && stage_chroma_row_start;
        calc_c_weight <= (a+b)+(c+d);
        // The first output x position is 0, 2 or 1 within its four-pixel group.
        for (int n=0; n<4; n++) begin
            automatic logic [1:0] rank = 2'(n) -
                (stage_x_rem==1 ? 2'd2 : stage_x_rem==2 ? 2'd1 : 2'd0);
            calc_active[n] <= active[rank];
            calc_fresh[n] <= x_fresh[rank] && (stage_y_rem==0 || second_row);
            calc_weights[n] <= stage_y_rem==1 ? 12'(horizontal[rank]) :
                                               12'(horizontal[rank])<<1;
        end
    end

    wire [6:0] ring_luma_y = calc_ly[6:0];
    wire [3:0] ring_chroma_y = 4'(calc_cy>=11 ? calc_cy-5'd11 : calc_cy);
    logic addr_luma, addr_chroma;
    logic [15:0] addr_luma_row;
    logic [10:0] addr_chroma_row;
    logic [8:0] addr_x;
    logic [6:0] addr_cx;
    logic [3:0] addr_active, addr_fresh;
    logic [11:0] addr_weights [0:3];
    logic addr_c_fresh;
    logic [9:0] addr_c_weight;
    always_ff @(posedge clk) begin
        addr_luma <= !reset && calc_luma;
        addr_chroma <= !reset && calc_chroma;
        addr_luma_row <= 16'(ring_luma_y)*16'd320;
        addr_chroma_row <= 11'(ring_chroma_y)*11'd80 + (calc_v ? 11'd880 : 11'd0);
        addr_x <= calc_x;
        addr_cx <= calc_cx;
        addr_active <= calc_active;
        addr_fresh <= calc_fresh;
        addr_weights <= calc_weights;
        addr_c_fresh <= calc_c_fresh;
        addr_c_weight <= calc_c_weight;
    end

    // The four physical lanes can straddle adjacent groups. Pipeline both
    // group addresses before driving the memory address mux.
    logic [1:0] calc_lane, addr_lane, write_lane;
    logic write_luma, write_chroma;
    logic [15:0] write_address, write_next_address;
    logic [10:0] chroma_write;
    logic [3:0] write_active, write_fresh;
    logic [11:0] write_weights [0:3];
    logic write_c_fresh;
    logic [9:0] write_c_weight;
    always_ff @(posedge clk) begin
        calc_lane <= stage_x_rem==1 ? 2'd2 : stage_x_rem==2 ? 2'd1 : 2'd0;
        addr_lane <= calc_lane;
        write_lane <= addr_lane;
        write_luma <= !reset && addr_luma;
        write_chroma <= !reset && addr_chroma;
        write_address <= addr_luma_row + 16'(addr_x);
        write_next_address <= addr_luma_row + 16'(addr_x) + 1'b1;
        chroma_write <= addr_chroma_row + 11'(addr_cx);
        write_active <= addr_active;
        write_fresh <= addr_fresh;
        write_weights <= addr_weights;
        write_c_fresh <= addr_c_fresh;
        write_c_weight <= addr_c_weight;
    end

    logic [1:0] rd_plane, group_index;
    logic [3:0] row_index;
    logic [15:0] read_group_base;
    logic [8:0] rd_left;
    logic clamp_row, last_block;
    logic [10:0] chroma_read;
    wire [15:0] luma_read = {read_group_base[15:2],group_index};
    // Reading owns the shared RAM read port until the worker has its rows.
    // Drain the update pipeline first, including a duplicate vertical tap.
    wire drained = !(duplicate || stage_valid || calc_luma || calc_chroma ||
                     addr_luma || addr_chroma || write_luma || write_chroma);
    wire fetch_luma = reading && drained && rd_plane==0;
    wire fetch_chroma = reading && drained && rd_plane!=0;
    wire [11:0] fetched [0:3];
    for (genvar lane=0; lane<4; lane++) begin : lanes
        (* ram_style="block",syn_ramstyle="block_ram" *)
        logic [11:0] memory [0:40959];
        wire next = lane==0 ? (|write_lane) : lane==1 ? write_lane[1] :
                    lane==2 ? (&write_lane) : 1'b0;
        wire update = write_luma && write_active[lane];
        wire [15:0] update_address = next ? write_next_address : write_address;
        logic [11:0] ram_data, forwarded_data, contribution;
        logic [15:0] pending_address;
        logic bypass, update_pending, fresh;
        wire [11:0] prior = bypass ? forwarded_data : ram_data;
        wire [11:0] total = contribution + (fresh ? 12'd0 : prior);
        assign fetched[lane] = ram_data;
        always_ff @(posedge clk) begin
            if (!reset && update_pending) memory[pending_address] <= total;
            if (update || fetch_luma) ram_data <= memory[update ? update_address : luma_read];
            if (update) begin
                pending_address <= update_address;
                contribution <= write_weights[lane];
                fresh <= write_fresh[lane];
                bypass <= update_pending && pending_address==update_address;
                forwarded_data <= total;
            end
            update_pending <= !reset && update;
        end
    end

    // The scaled 8x8 chroma mean is the source 12x12 mean. Store the
    // source sum so both output paths use the same divide-by-nine pipeline.
    function automatic logic [10:0] chroma_line(input logic [10:0] y);
        logic [5:0] block_row;
        block_row = y>704 ? 6'd44 : y[9:4];
        return 11'(block_row%6'd11)*11'd80;
    endfunction
    (* ram_style="block",syn_ramstyle="block_ram" *)
    logic [15:0] chroma_memory [0:1759];
    logic [15:0] chroma_fetched, chroma_forward;
    logic [10:0] chroma_pending_address;
    logic [9:0] chroma_contribution;
    logic chroma_pending, chroma_fresh, chroma_bypass;
    wire [15:0] prior_chroma = chroma_bypass ? chroma_forward : chroma_fetched;
    wire [15:0] next_chroma = 16'(chroma_contribution) + (chroma_fresh ? 16'd0 : prior_chroma);
    always_ff @(posedge clk) begin
        if (!reset && chroma_pending) chroma_memory[chroma_pending_address] <= next_chroma;
        if (write_chroma || fetch_chroma)
            chroma_fetched <= chroma_memory[write_chroma ? chroma_write : chroma_read];
        if (write_chroma) begin
            chroma_pending_address <= chroma_write;
            chroma_contribution <= write_c_weight;
            chroma_fresh <= write_c_fresh;
            chroma_bypass <= chroma_pending && chroma_pending_address==chroma_write;
            chroma_forward <= next_chroma;
        end
        chroma_pending <= !reset && write_chroma;
    end

    logic pending, rounding, normalized;
    logic [1:0] pending_group, rounded_group, normalized_group;
    logic pending_chroma, rounded_chroma, normalized_chroma;
    logic pending_retire, rounded_retire, normalized_retire;
    logic [11:0] rounded [0:3];
    wire [15:0] rounded_chroma_sum = chroma_fetched + 16'd72;
    logic [31:0] normalized_pixels;
    for (genvar lane=0; lane<4; lane++) begin : normalize_lanes
        (* use_dsp="yes" *) logic [23:0] product;
        always_ff @(posedge clk) begin
            rounded[lane] <= lane==0 && pending_chroma ? rounded_chroma_sum[15:4] :
                                                          fetched[lane]+12'd4;
            // For 0 <= n <= 2299, floor(n*3641/32768) == floor(n/9).
            product <= rounded[lane]*12'd3641;
        end
        assign normalized_pixels[8*lane+:8] = product[22:15];
    end

    logic [95:0] groups;
    wire [15:0] initial_row = READ_BASE[16*block_y[9:4]+:16];
    wire [15:0] last_ring_base = 16'd40640+16'(rd_left);
    always_ff @(posedge clk) begin
        if (reset) begin
            reading <= 0;
            consumed <= 0;
            pending <= 0;
            rounding <= 0;
            normalized <= 0;
            row_valid <= 0;
        end else begin
            row_valid <= 0;
            pending <= fetch_luma || fetch_chroma;
            rounding <= pending;
            normalized <= rounding;
            pending_group <= group_index;
            rounded_group <= pending_group;
            normalized_group <= rounded_group;
            pending_chroma <= fetch_chroma;
            rounded_chroma <= pending_chroma;
            normalized_chroma <= rounded_chroma;
            pending_retire <= fetch_chroma && rd_plane==2 && last_block;
            rounded_retire <= pending_retire;
            normalized_retire <= rounded_retire;
            if (start) begin
                reading <= 1;
                rd_plane <= plane;
                rd_left <= block_x[10:2];
                read_group_base <= initial_row+16'(block_x[10:2]);
                chroma_read <= chroma_line(block_y)+11'(block_x[10:4])+
                               (plane==2 ? 11'd880 : 11'd0);
                clamp_row <= block_y>704;
                group_index <= 0;
                row_index <= 0;
                last_block <= block_x==1264 && block_y[5:0]==48;
            end
            if (fetch_luma) begin
                group_index <= group_index + 1'b1;
                if (&group_index) begin
                    row_index <= row_index + 1'b1;
                    if (&row_index) reading <= 0;
                    else if (!clamp_row)
                        read_group_base <= read_group_base==last_ring_base ?
                                           16'(rd_left) : read_group_base+16'd320;
                end
            end
            if (fetch_chroma) reading <= 0;
            if (normalized) begin
                if (!normalized_chroma) begin
                    if (&normalized_group) begin
                        pixels <= {normalized_pixels,groups};
                        row_valid <= 1;
                    end else groups[32*normalized_group+:32] <= normalized_pixels;
                end else begin
                    pixels <= {120'd0,normalized_pixels[7:0]};
                    row_valid <= 1;
                    if (normalized_retire) consumed <= consumed + 1'b1;
                end
            end
        end
    end
endmodule
