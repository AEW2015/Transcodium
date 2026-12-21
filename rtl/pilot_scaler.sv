`timescale 1ns/1ps
// Separable 2:1 area filtering of tiled 1920x1080 I420 to 960x540.
// A stripe is 64 luma lines. The two stripe banks allow the next
// source band to progress as long as it cannot hit the reader's bank.
module pilot_scaler (
    input logic clk, reset,
    input logic accept,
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
    logic [4:0] source_sb_x, source_sb_y;
    logic [3:0] source_block;
    logic [3:0] written, consumed;
    wire [3:0] source_stripe = source_sb_y[4:1];
    // Reserve the current stripe if it is the oldest unread stripe or
    // its successor. The input finishes a whole stripe every two bands.
    assign ready = !reset && source_sb_y < 17 &&
                   {1'b0,source_stripe} <= {1'b0,consumed} + 5'd1;
    assign available = written != consumed;

    wire luma_in = pixel_plane == 0;
    wire [8:0] source_word = luma_in ?
        {source_sb_x,source_block[2],source_block[0],pixel_word[1:0]} :
        {1'b0,source_sb_x,source_block[2],source_block[0],pixel_word[0]};
    wire [5:0] source_row = luma_in ?
        {source_block[3],source_block[1],pixel_word[5:2]} :
        {1'b0,source_block[3],source_block[1],pixel_word[3:1]};
    wire visible_row = source_sb_y < 16 || (luma_in ? source_row < 56 : source_row < 28);
    wire block_end = pixel_word == 95;
    wire sb_end = block_end && (&source_block);
    wire band_end = sb_end && source_sb_x == 29;
    wire stripe_end = band_end && (source_sb_y[0] || source_sb_y == 16);
    wire [5:0] output_row = luma_in ?
        {source_sb_y[0],source_row[5:1]} : {1'b0,source_sb_y[0],source_row[4:1]};

    // Power-of-two strides. Each parity uses addresses 0..8191
    // for luma and two 2048-word slots for U and V.
    function automatic logic [13:0] address(
        input logic [1:0] component,
        input logic [5:0] row,
        input logic [6:0] column
    );
        if (component == 0) return {1'b0,row,column};
        return {2'b10,component == 2,row[4:0],column[5:0]};
    endfunction

    function automatic logic [7:0] average2(input logic [7:0] a,b);
        logic [8:0] sum;
        sum = 9'(a) + 9'(b) + 9'd1;
        return sum[8:1];
    endfunction

    // An aligned word yields one even and one odd horizontal output.
    // The previous source row's four word pairs fit in 64 registers:
    // both rows of each vertical pair are in the same Morton block.
    logic [15:0] previous_row [0:3];
    logic [15:0] horizontal;
    logic [1:0] pair_slot;
    logic [13:0] address_pending;
    logic odd_pending, valid_pending, bank_pending, publish_pending;
    logic write_valid, write_bank, write_publish;
    logic [13:0] write_address;
    logic [3:0] write_mask;
    logic [7:0] write_even_value, write_odd_value;

    always_ff @(posedge clk) begin
        if (reset) begin
            source_sb_x <= 0;
            source_sb_y <= 0;
            source_block <= 0;
            valid_pending <= 0;
            publish_pending <= 0;
            write_valid <= 0;
            write_publish <= 0;
            written <= 0;
        end else begin
            if (accept && block_end) source_block <= source_block + 1'b1;
            if (accept && sb_end) source_sb_x <= band_end ? 0 : source_sb_x + 1'b1;
            if (accept && band_end) source_sb_y <= source_sb_y + 1'b1;
            valid_pending <= accept && visible_row;
            publish_pending <= accept && stripe_end;
            write_valid <= valid_pending && odd_pending;
            write_publish <= publish_pending;
            if (write_publish) written <= written + 1'b1;
            if (valid_pending && !odd_pending) previous_row[pair_slot] <= horizontal;
        end
        if (accept) begin
            horizontal <= {average2(pixel_data[23:16],pixel_data[31:24]),
                           average2(pixel_data[7:0],pixel_data[15:8])};
            pair_slot <= source_word[1:0];
            address_pending <= address(pixel_plane,output_row,source_word[8:2]);
            odd_pending <= source_row[0];
            bank_pending <= source_stripe[0];
        end
        write_address <= address_pending;
        write_bank <= bank_pending;
        write_mask <= 4'b0001 << pair_slot;
        write_even_value <= average2(previous_row[pair_slot][7:0],horizontal[7:0]);
        write_odd_value <= average2(previous_row[pair_slot][15:8],horizontal[15:8]);
    end

    logic reading, pending;
    logic [1:0] read_plane;
    logic [5:0] read_row;
    logic [6:0] read_column;
    logic [3:0] read_index, result_index;
    logic second_group, result_group, last_block, last_stripe;
    wire [5:0] last_visible = read_plane == 0 ? 6'd27 : 6'd13;
    wire [5:0] sampled_row = last_stripe && read_row > last_visible ? last_visible : read_row;
    wire [13:0] read_address = address(read_plane,sampled_row,
                                      read_column + 7'(second_group));
    wire [31:0] bank_even [0:1];
    wire [31:0] bank_odd [0:1];
    for (genvar b=0; b<2; b++) begin : stripe
        wire fetch = !reset && reading && consumed[0] == 1'(b);
        wire store = !reset && write_valid && write_bank == 1'(b);
        wire [13:0] ram_address = store ? write_address : read_address;
        SP512K #(.OUTREG("NO_REG"), .GSR("DISABLED"), .ECC_BYTE_SEL("BYTE_EN")) even_samples (
            .CLK(clk), .AD(ram_address), .CS(1'b1), .CE(fetch || store),
            .WE(store), .DI({4{write_even_value}}), .DO(bank_even[b]),
            .BYTEEN_N(~write_mask), .RSTOUT(1'b0), .CEOUT(1'b1), .ERRDECA(), .ERRDECB()
        );
        SP512K #(.OUTREG("NO_REG"), .GSR("DISABLED"), .ECC_BYTE_SEL("BYTE_EN")) odd_samples (
            .CLK(clk), .AD(ram_address), .CS(1'b1), .CE(fetch || store),
            .WE(store), .DI({4{write_odd_value}}), .DO(bank_odd[b]),
            .BYTEEN_N(~write_mask), .RSTOUT(1'b0), .CEOUT(1'b1), .ERRDECA(), .ERRDECB()
        );
`ifdef VERILATOR
        always_ff @(posedge clk) if (fetch && store)
            $fatal(1, "pilot stripe read/write collision");
`endif
    end

    wire [31:0] fetched_even = bank_even[consumed[0]];
    wire [31:0] fetched_odd = bank_odd[consumed[0]];
    wire [63:0] fetched = {fetched_odd[31:24],fetched_even[31:24],
                           fetched_odd[23:16],fetched_even[23:16],
                           fetched_odd[15:8], fetched_even[15:8],
                           fetched_odd[7:0],  fetched_even[7:0]};
    wire [9:0] chroma_low = 10'(fetched[7:0]) + 10'(fetched[15:8]) +
                            10'(fetched[23:16]) + 10'(fetched[31:24]);
    wire [9:0] chroma_high = 10'(fetched[39:32]) + 10'(fetched[47:40]) +
                             10'(fetched[55:48]) + 10'(fetched[63:56]);
    logic [9:0] chroma_low_reg, chroma_high_reg;
    logic chroma_pending, chroma_last;
    logic [13:0] chroma_sum;
    wire [13:0] next_chroma_sum = chroma_sum + 14'(chroma_low_reg) + 14'(chroma_high_reg);
    logic [63:0] first_group;

    always_ff @(posedge clk) begin
        if (reset) begin
            reading <= 0;
            pending <= 0;
            chroma_pending <= 0;
            consumed <= 0;
            row_valid <= 0;
        end else begin
            row_valid <= 0;
            pending <= reading;
            chroma_pending <= pending && read_plane != 0;
            if (start) begin
                reading <= 1;
                read_plane <= plane;
                read_row <= plane == 0 ? block_y[5:0] : {1'b0,block_y[5:1]};
                read_column <= plane == 0 ? block_x[9:3] : {1'b0,block_x[9:4]};
                read_index <= 0;
                second_group <= 0;
                last_block <= block_x == 944 && block_y[5:0] == 48;
                last_stripe <= block_y[10:6] == 8;
                chroma_sum <= 32;
            end
            if (reading) begin
                result_group <= second_group;
                result_index <= read_index;
                if (read_plane == 0) second_group <= !second_group;
                if (read_plane != 0 || second_group) begin
                    read_row <= read_row + 1'b1;
                    read_index <= read_index + 1'b1;
                    if (read_index == (read_plane == 0 ? 4'd15 : 4'd7)) reading <= 0;
                end
            end
            if (pending && read_plane == 0) begin
                if (result_group) begin
                    pixels <= {fetched,first_group};
                    row_valid <= 1;
                end else first_group <= fetched;
            end
            if (pending && read_plane != 0) begin
                chroma_low_reg <= chroma_low;
                chroma_high_reg <= chroma_high;
                chroma_last <= result_index == 7;
            end
            if (chroma_pending) begin
                chroma_sum <= next_chroma_sum;
                if (chroma_last) begin
                    pixels <= {120'd0,next_chroma_sum[13:6]};
                    row_valid <= 1;
                    if (read_plane == 2 && last_block) consumed <= consumed + 1'b1;
                end
            end
        end
    end
endmodule

`ifdef VERILATOR
// Synchronous read, active-low byte enables and undefined output on
// write. Require the same mode that the implementation must select.
module SP512K #(
    parameter OUTREG = "NO_REG",
    parameter GSR = "DISABLED",
    parameter ECC_BYTE_SEL = "ECC_EN"
)(
    input logic [31:0] DI,
    input logic [13:0] AD,
    input logic CLK, CE, WE, CS, RSTOUT, CEOUT,
    input logic [3:0] BYTEEN_N,
    output logic [31:0] DO,
    output logic [1:0] ERRDECA, ERRDECB
);
    logic [31:0] memory [0:16383];
    initial if (ECC_BYTE_SEL != "BYTE_EN" || OUTREG != "NO_REG" || GSR != "DISABLED")
        $fatal(1, "pilot stripe instantiated with unsupported RAM mode");
    assign ERRDECA = 0;
    assign ERRDECB = 0;
    always_ff @(posedge CLK) if (CE && CS) begin
        if (WE) begin
            for (int lane=0; lane<4; lane++)
                if (!BYTEEN_N[lane]) memory[AD][8*lane+:8] <= DI[8*lane+:8];
            DO <= ~DI;
        end else DO <= memory[AD];
    end
endmodule
`endif
