`timescale 1ns/1ps
// Accept padded I420 from imx477_av1_source. As with av2_means, reset between
// frames and abort on invalid. Output Morton-ordered blocks within each SB64.
// No frame store. Adapt the AV1 strip_store transposing stripe and UV sums,
// packing the leading luma word into 36-bit BRAM parity bits to save two RAMs.
module av2_ac_strips #(
    parameter int N = 36
) (
    input logic clk, reset,
    input logic pixel_valid,
    output logic pixel_ready,
    input logic [1:0] pixel_plane,
    input logic [10:0] pixel_x, pixel_y,
    input logic [31:0] pixel_data,
    output logic invalid, complete, block_valid,
    input logic block_ready,
    output logic [23:0] means,
    output logic [15:0] ysum,
    output logic [(N-1)*8-1:0] ac
);
    localparam int PAIRS = N == 36 ? 4 : 5;
    logic [4:0] sb_x, sb_y;
    logic [3:0] sub;
    wire [6:0] bx = {sb_x,sub[2],sub[0]};
    wire [6:0] by = {sb_y,sub[3],sub[1]};

    // A 32x32 array of cells. Each holds two rows of 64 Y samples. Swap axes
    // every 64 lines so releasing one SB frees one pair of lines. The two
    // unused columns (30,31) permit four lines before the first release.
    function automatic logic [9:0] cell_addr(input logic [4:0] x, input logic [6:1] y);
        logic [4:0] pair_idx;
        pair_idx = y[5:1] - 5'd2;
        return y[6] ? {x,pair_idx} : {pair_idx,x};
    endfunction

    logic [6:0] filled, filled_d, committed;
    logic [2:0] plane_done;
    logic [10:0] next_x [0:2], next_y [0:2];
    wire full = filled == {sb_y,2'b0} + 7'd8;
    wire waiting = pixel_plane == 0 && filled[6:2] != sb_y &&
                   next_y[0][5:1] >= 5'd2 && next_y[0][5:1] - 5'd2 >= sb_x;
    assign complete = filled == 68;
    assign pixel_ready = !reset && !full && !waiting;
    wire [1:0] p = pixel_plane == 3 ? 0 : pixel_plane;
    wire valid_position = pixel_plane != 3 && !complete && !plane_done[p] &&
                          pixel_x == next_x[p] && pixel_y == next_y[p];
    wire accept = pixel_valid && pixel_ready;
    assign invalid = accept && !valid_position;
    wire line_end = pixel_x == (p == 0 ? 1916 : 956);
    wire plane_end = line_end && (p == 0 ? &pixel_y[3:0] : &pixel_y[2:0]);
    wire [2:0] finished = plane_done | (3'b001 << p);
    always_ff @(posedge clk) begin
        if (reset) begin
            filled <= 0;
            filled_d <= 0;
            committed <= 0;
            plane_done <= 0;
            for (int i=0; i<3; i++) begin
                next_x[i] <= 0;
                next_y[i] <= 0;
            end
        end else begin
            filled_d <= filled;
            committed <= filled_d;
            if (accept && valid_position) begin
                next_x[p] <= line_end ? 0 : pixel_x + 11'd4;
                if (line_end) next_y[p] <= pixel_y + 1'b1;
                if (plane_end) begin
                    plane_done <= &finished ? 0 : finished;
                    if (&finished) filled <= filled + 1'b1;
                end
            end
        end
    end

    // Interleaved U/V, each half-block summed over eight rows. The first
    // contribution always ignores the previous value in the partial RAM.
    (* ram_style = "distributed" *) logic [12:0] partial [0:511];
    logic [12:0] left [0:1];
    logic [8:0] col;
    logic [2:0] row, write_slot;
    logic [9:0] four;
    logic uv_valid;
    wire [12:0] half_sum = (row == 0 ? 13'd0 : partial[col]) + 13'(four);
    wire [13:0] rounded = 14'(left[col[8]]) + 14'(half_sum) + 14'd32;
    logic put;
    logic [10:0] put_addr;
    logic [7:0] put_mean;
    always_ff @(posedge clk) begin
        uv_valid <= !reset && accept && valid_position && p != 0;
        col <= {p[1],pixel_x[9:2]};
        row <= pixel_y[2:0];
        write_slot <= filled[2:0];
        four <= 10'(pixel_data[7:0]) + 10'(pixel_data[15:8]) +
                10'(pixel_data[23:16]) + 10'(pixel_data[31:24]);
        if (uv_valid) begin
            partial[col] <= half_sum;
            if (!col[0]) left[col[8]] <= half_sum;
        end
        put <= !reset && uv_valid && &row && col[0];
        put_addr <= {write_slot,col[8:1]};
        put_mean <= 8'(rounded >> 6);
    end

    // The other fifteen words fit two banks of fifteen 1Kx36 BRAMs.
    // Store (w1,w2), ..., (w13,w14) in lanes 0..6 and 8..14. Lane 7
    // holds w15 from both rows. The high nibbles of w1..w8 reconstruct w0.
    logic [31:0] first_word;
    logic [13:0] wr_addr;
    logic [35:0] wr_data;
    logic [1:0] wr_en;
    wire [3:0] word_idx = pixel_x[5:2];
    wire [3:0] word_off = word_idx - 1'b1;
    wire wr_bank = word_idx == 15 ? pixel_y[0] : word_off[0];
    wire [3:0] wr_lane = word_idx == 15 ? 4'd7 : {pixel_y[0],word_off[3:1]};
    always_ff @(posedge clk) begin
        wr_en <= 0;
        if (!reset && accept && valid_position && p == 0) begin
            if (word_idx == 0) first_word <= pixel_data;
            else begin
                first_word <= {4'd0,first_word[31:4]};
                wr_en <= 2'b01 << wr_bank;
            end
        end
        wr_addr <= {wr_lane, cell_addr(pixel_x[10:6],pixel_y[6:1])};
        wr_data <= {first_word[3:0],pixel_data};
    end

    logic computing, reading;
    logic [3:0] row_no;
    logic [2:0] phase;
    wire start = !reset && !computing && by < committed;
    wire retire = reading && row_no == 15 && phase == 3'(PAIRS-1);
    logic done;
    wire take = done && (!block_valid || block_ready);
    always_ff @(posedge clk) begin
        if (reset) begin
            computing <= 0;
            reading <= 0;
            sb_x <= 0;
            sb_y <= 0;
            sub <= 0;
        end else begin
            if (take) computing <= 0;
            if (start) begin
                computing <= 1;
                reading <= 1;
                row_no <= 0;
                phase <= 0;
            end else if (reading) begin
                if (phase == 3'(PAIRS-1)) begin
                    row_no <= row_no + 1'b1;
                    phase <= 0;
                end else phase <= phase + 1'b1;
            end
            // All memory requests for this block are now in the pipeline.
            if (retire) begin
                reading <= 0;
                sub <= sub + 1'b1;
                if (&sub) begin
                    sb_x <= sb_x == 29 ? 0 : sb_x + 1'b1;
                    if (sb_x == 29) sb_y <= sb_y + 1'b1;
                end
            end
        end
    end

    logic [15:0] uv;
    for (genvar i=0; i<2; i++) begin : chroma
        (* ram_style = "distributed" *) logic [7:0] data [0:1023];
        always_ff @(posedge clk) begin
            if (put && put_addr[7] == i) data[{put_addr[10:8],put_addr[6:0]}] <= put_mean;
            if (start) uv[i*8+:8] <= data[{by[2:0],bx}];
        end
    end

    // Four dual-bank reads per row. For the first quarter fetch w1..w8
    // to assemble w0. Subsequent quarters need only three bank pairs.
    wire [2:0] base = bx[1:0] == 0 ? 3'd0 : {bx[1:0],1'b0} - 1'b1;
    wire [2:0] lane_idx = base + phase;
    wire [3:0] rd_lane = lane_idx == 7 ? 4'd7 : {row_no[0],lane_idx};
    logic [13:0] rd_addr;
    logic [35:0] bank_data [0:1];
    logic [4:0] tag0, tag1, tag2;
    logic fetch0, fetch1, fetch2;
    always_ff @(posedge clk) begin
        rd_addr <= {rd_lane,cell_addr(sb_x,{by[2:0],row_no[3:1]})};
        tag0 <= {row_no[0],bx[1:0],phase[1:0]};
        tag1 <= tag0;
        tag2 <= tag1;
        fetch0 <= !reset && reading && phase < 4;
        fetch1 <= !reset && fetch0;
        fetch2 <= !reset && fetch1;
    end
    for (genvar i=0; i<2; i++) begin : banks
        (* ram_style = "block" *) logic [35:0] ram [0:15359];
        logic [35:0] fetched;
        always_ff @(posedge clk) begin
            if (wr_en[i]) ram[wr_addr] <= wr_data;
            if (fetch0) fetched <= ram[rd_addr];
            bank_data[i] <= fetched;
        end
    end

    logic row_valid;
    logic [127:0] row_data;
    wire [1:0] part = tag2[1:0];
    always_ff @(posedge clk) begin
        row_valid <= !reset && fetch2 && part == 3;
        if (fetch2) begin
            if (tag2[3:2] == 0) begin
                row_data[part*8+:8] <= {bank_data[1][35:32],bank_data[0][35:32]};
                if (part == 0) row_data[95:32] <= {bank_data[1][31:0],bank_data[0][31:0]};
                if (part == 1) row_data[127:96] <= bank_data[0][31:0];
            end else begin
                if (part == 0) row_data[31:0] <= bank_data[1][31:0];
                if (part == 1) row_data[95:32] <= {bank_data[1][31:0],bank_data[0][31:0]};
                if (part == 2) row_data[127:96] <= &tag2[4:2] ? bank_data[1][31:0] : bank_data[0][31:0];
            end
        end
    end

    logic [15:0] block_sum;
    logic [(N-1)*8-1:0] block_ac;
    wire [15:0] rounded_y = block_sum + 16'd128;
    av2_ac_forward #(.N(N)) transform (
        .clk, .reset, .row_valid, .row_data, .done, .take,
        .ysum(block_sum), .ac(block_ac)
    );
    // Keep a completed block stable while the next block is being computed.
    always_ff @(posedge clk) begin
        if (reset) block_valid <= 0;
        else if (!block_valid || block_ready) block_valid <= done;
        if (take) begin
            means <= {uv,8'(rounded_y >> 8)};
            ysum <= block_sum;
            ac <= block_ac;
        end
    end
endmodule
