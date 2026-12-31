// One ProRes 4:2:2 slice component per job. The descriptor comes from the
// trusted structural parser, including the checked quantizer and weight matrix.
// Bank ownership changes only after the entropy result, so an invalid component
// cannot release a pixel. Accept the next job while the previous one renders.
module p4v2_prores_plane_decode #(
    parameter int BANK_LOG2 = 1,
    parameter bit PACK_422 = 1'b0
) (
    input  logic clk, rst,
    input  logic start_valid,
    output logic start_ready,
    input  logic [2:0] log2_blocks,
    input  logic [7:0] quant_index,
    input  logic matrix_write,
    input  logic [3:0] matrix_address,
    input  logic [63:0] matrix_data,
    input  logic use_chroma, use_default,
    input  logic in_valid,
    output logic in_ready,
    input  logic [31:0] in_word,
    input  logic [2:0] in_bytes,
    input  logic in_last,

    output logic pixel_valid,
    input  logic pixel_ready,
    output logic [79:0] pixels,
    output logic [4:0] pixel_block,
    output logic [2:0] pixel_col,
    output logic pixel_plane_last,
    output logic done_valid,
    input  logic done_ready,
    output logic [2:0] done_status
);
    // A worker starts one Y, Cb, Cr triplet per slice. The 4:2:2 chroma
    // planes each need half a page, so three owners still fit two pages.
    localparam int PAGE_BITS = PACK_422 ? 1 : BANK_LOG2;
    localparam int BANKS = PACK_422 ? 3 : 1 << BANK_LOG2;
    localparam int SLOT_BITS = $clog2(BANKS);
    function automatic logic [SLOT_BITS-1:0] next_bank(input logic [SLOT_BITS-1:0] slot);
        if (PACK_422 && slot == SLOT_BITS'(2))
            return '0;
        return slot + 1'b1;
    endfunction
    typedef enum logic [1:0] {EMPTY, FILLING, SEALED} bank_t;
    typedef enum logic {WAIT_BANK, READ_ROWS} read_state_t;
    bank_t owner [BANKS];
    read_state_t read_state;
    logic [SLOT_BITS-1:0] write_bank, read_bank;
    logic [BANKS-1:0] write_bank_onehot;
    logic [2:0] active_log2;
    logic vlc_ready, vlc_result, vlc_coeff_valid;
    logic [2:0] vlc_status, bank_status [BANKS];
    logic [10:0] vlc_coeff_index;
    logic signed [15:0] vlc_coeff_value;
    logic [2:0] bank_log2 [BANKS];
    logic [9:0] bank_scale [BANKS];
    // The worker validates all required rows before it can issue a
    // plane. Matrices remain constant through the last plane's retirement.
    (* ramstyle = "M20K" *) logic [63:0] matrix_rows [16];
    logic bank_chroma [BANKS], bank_default [BANKS];
    logic [63:0] matrix_row_q;
    logic default_q;
    logic [4:0] block_index;
    logic [5:0] frequency_index, raster_index;
    logic [PAGE_BITS+7:0] write_address, read_address;
    logic [8:0] rows_issued, columns_retired, rows_total;
    logic stage0_valid, stage1_valid, stage2_valid;
    logic idct_ready, idct_valid, idct_out_ready, advance, read_enable;
    logic [127:0] weighted;
    logic [2:0] report_read, report_write;
    logic [3:0] report_used;
    // Keep the small report FIFO near its worker's completion controls.
    (* ramstyle = "logic" *) logic [11:0] report_fifo [8];
    logic [8:0] report_rows;
    logic report_push, report_pop, reports_pending, plane_retired;

    // Inverse of the progressive scan table in RDD 36 Figure 4.
    localparam logic [5:0] RASTER [64] = '{
        0,1,8,9,2,3,10,11,16,17,24,25,18,19,26,27,
        4,5,12,20,13,6,7,14,21,28,29,22,15,23,30,31,
        32,33,40,48,41,34,35,42,49,56,57,50,43,36,37,44,
        51,58,59,52,45,38,39,46,53,60,61,54,47,55,62,63
    };

    assign start_ready = !rst && owner[write_bank] == EMPTY && vlc_ready;
    assign reports_pending = report_used != 0;
    assign {done_status, report_rows} = report_fifo[report_read];
    assign done_valid = !rst && reports_pending && (done_status != 0 || plane_retired);
    assign report_push = !rst && read_state == WAIT_BANK && owner[read_bank] == SEALED && report_used < 4'd8;
    assign report_pop = done_valid && done_ready;

    p4v2_prores_coefficients entropy (
        .clk, .rst, .start_valid(start_valid && start_ready), .start_ready(vlc_ready),
        .log2_blocks, .in_valid, .in_ready, .in_word, .in_bytes, .in_last,
        .coeff_valid(vlc_coeff_valid), .coeff_ready(1'b1), .coeff_index(vlc_coeff_index),
        .coeff_value(vlc_coeff_value), .done_valid(vlc_result), .done_ready(1'b1), .done_status(vlc_status)
    );

    assign block_index = vlc_coeff_index[4:0] & ((5'd1 << active_log2) - 5'd1);
    assign frequency_index = 6'(vlc_coeff_index >> active_log2);
    assign raster_index = RASTER[frequency_index];
    if (PACK_422) begin : packed_addresses
        assign write_address = {|write_bank, write_bank == 0 ? block_index[4] : write_bank == 2,
                                block_index[3:0], raster_index[5:3]};
        assign read_address = {|read_bank, read_bank == 0 ? rows_issued[7] : read_bank == 2,
                               rows_issued[6:0]};
        `ifndef SYNTHESIS
        // The board reset synchronizer takes a clock to reach the worker.
        logic reset_seen = 1'b0;
        always @(posedge clk) begin
            if (rst) reset_seen <= 1'b1;
            else if (!reset_seen) assert (!start_valid && !vlc_coeff_valid && !read_enable);
        end
        always @(posedge clk) if (reset_seen && !rst) begin
            assert (write_bank < 3 && read_bank < 3);
            assert ($onehot(write_bank_onehot) && write_bank_onehot[write_bank]);
            if (start_valid && start_ready)
                assert (log2_blocks >= 1 && (write_bank == 0 ? log2_blocks <= 5 : log2_blocks <= 4));
            if (vlc_coeff_valid) begin
                assert (owner[write_bank] == FILLING);
                assert (write_bank == 0 || !block_index[4]);
                if (read_enable) assert (read_address != write_address && read_bank != write_bank);
            end
            if (read_enable) assert (owner[read_bank] == SEALED &&
                                      (read_bank == 0 || !rows_issued[7]));
        end
        `endif
    end else begin : equal_addresses
        assign write_address = {write_bank, block_index, raster_index[5:3]};
        assign read_address = {read_bank, rows_issued[7:0]};
    end
    assign rows_total = 9'd8 << bank_log2[read_bank];

    assign advance = !stage2_valid || idct_ready;
    assign read_enable = !rst && advance && read_state == READ_ROWS;
    assign idct_out_ready = reports_pending && done_status == 0 && !plane_retired && pixel_ready;
    assign pixel_valid = idct_valid && reports_pending && done_status == 0 && !plane_retired;
    assign pixel_block = columns_retired[7:3];
    assign pixel_plane_last = pixel_valid && columns_retired + 9'd1 == report_rows;

    p4v2_prores_idct8x8 transform (
        .clk, .rst, .in_valid(stage2_valid), .in_ready(idct_ready), .in_weighted(weighted),
        .out_valid(idct_valid), .out_ready(idct_out_ready), .out_samples(pixels), .out_col(pixel_col),
        .out_last()
    );

    // One synchronous 64-bit row read per accepted coefficient row.
    // Read address and literal flag always follow the retiring bank.
    always_ff @(posedge clk) begin
        if (matrix_write)
            matrix_rows[matrix_address] <= matrix_data;
        if (read_enable) begin
            matrix_row_q <= matrix_rows[{bank_chroma[read_bank], rows_issued[2:0]}];
            default_q <= bank_default[read_bank];
        end
    end
    `ifndef SYNTHESIS
    always @(posedge clk) if (!rst && matrix_write) begin
        assert (!read_enable && !start_valid);
        for (int b=0; b<BANKS; b++) assert (owner[b] == EMPTY);
    end
    `endif

    // A row is either absent, or its eight RAM words are all initialized.
    // Clearing just this owner's row map at admission invalidates all old
    // data, including rows left untouched by subsequent sparse components.
    logic [BANKS-1:0] present_row, existing_row;
    logic stage0_present;
    for (genvar slot = 0; slot < BANKS; slot++) begin : presence
        localparam int BITS = (PACK_422 && slot != 0) ? 7 : 8;
        logic [(1<<BITS)-1:0] rows;
        assign present_row[slot] = rows[read_address[BITS-1:0]];
        assign existing_row[slot] = write_bank_onehot[slot] && rows[write_address[BITS-1:0]];
        always_ff @(posedge clk) begin
            if (start_valid && start_ready && write_bank_onehot[slot])
                rows <= '0;
            else if (vlc_coeff_valid && write_bank_onehot[slot])
                rows[write_address[BITS-1:0]] <= 1'b1;
        end
    end
    wire first_write = !(|existing_row);
    always_ff @(posedge clk) if (read_enable) stage0_present <= present_row[read_bank];

    for (genvar col = 0; col < 8; col++) begin : coefficient_bank
        // The first coefficient populates its column and zeros the others
        // on the same edge. Later writes leave the other columns intact.
        wire selected = raster_index[2:0] == 3'(col);
        logic [15:0] coeff_memory [256 << PAGE_BITS];
        logic [15:0] stage0_coeff, stage1_coeff;
        wire [7:0] stage0_weight = default_q ? 8'd4 : matrix_row_q[8*col +: 8];
        logic [9:0] stage0_scale;
        logic [15:0] stage1_weight;
        logic signed [31:0] full_product;
        assign full_product = $signed(stage1_coeff) * $signed(stage1_weight);
        always_ff @(posedge clk) begin
            if (vlc_coeff_valid && (selected || first_write))
                coeff_memory[write_address] <= selected ? vlc_coeff_value : 16'd0;
            if (read_enable) begin
                stage0_coeff <= coeff_memory[read_address];
                stage0_scale <= bank_scale[read_bank];
            end
            if (advance) begin
                stage1_coeff <= stage0_present ? stage0_coeff : 16'd0;
                // 63 × 512 = 32,256, which fits positive signed 16-bit.
                stage1_weight <= 16'(stage0_weight * stage0_scale);
                // Keep the low 16 bits at the reference coefficient boundary.
                weighted[16*col +: 16] <= full_product[15:0];
            end
        end
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            write_bank <= '0;
            write_bank_onehot <= {{(BANKS-1){1'b0}}, 1'b1};
            active_log2 <= '0;
            read_bank <= '0;
            for (int bank = 0; bank < BANKS; bank++) owner[bank] <= EMPTY;
            read_state <= WAIT_BANK;
            stage0_valid <= 1'b0;
            stage1_valid <= 1'b0;
            stage2_valid <= 1'b0;
            report_read <= 0;
            report_write <= 0;
            report_used <= 0;
            columns_retired <= 0;
            plane_retired <= 1'b0;
        end else begin
            if (advance) begin
                stage0_valid <= read_enable;
                stage1_valid <= stage0_valid;
                stage2_valid <= stage1_valid;
            end
            if (start_valid && start_ready) begin
                active_log2 <= log2_blocks;
                owner[write_bank] <= FILLING;
                bank_log2[write_bank] <= log2_blocks;
                bank_chroma[write_bank] <= use_chroma;
                bank_default[write_bank] <= use_default;
                bank_scale[write_bank] <= quant_index <= 8'd128 ? {2'd0, quant_index}
                                                              : {quant_index, 2'b0} - 10'd384;
            end
            if (vlc_result) begin
                owner[write_bank] <= SEALED;
                bank_status[write_bank] <= vlc_status;
                write_bank <= next_bank(write_bank);
                write_bank_onehot <= (write_bank_onehot << 1) | (write_bank_onehot >> (BANKS-1));
            end
            if (pixel_valid && pixel_ready) begin
                columns_retired <= columns_retired + 9'd1;
                if (pixel_plane_last) plane_retired <= 1'b1;
            end
            if (report_pop) begin
                report_read <= report_read + 1'b1;
                columns_retired <= 0;
                plane_retired <= 1'b0;
            end
            if (report_push) begin
                report_fifo[report_write] <= {bank_status[read_bank], rows_total};
                report_write <= report_write + 1'b1;
            end
            report_used <= report_used + {3'd0, report_push} - {3'd0, report_pop};

            // The last row has passed the memory boundary when accepted into
            // stage zero. The completion FIFO preserves the original plane
            // order while a following plane enters the transform pipeline.
            case (read_state)
                WAIT_BANK: if (report_push) begin
                    rows_issued <= 0;
                    if (bank_status[read_bank] == 0)
                        read_state <= READ_ROWS;
                    else begin
                        owner[read_bank] <= EMPTY;
                        read_bank <= next_bank(read_bank);
                    end
                end
                READ_ROWS: if (read_enable) begin
                    rows_issued <= rows_issued + 9'd1;
                    if (rows_issued + 9'd1 == rows_total) begin
                        owner[read_bank] <= EMPTY;
                        read_bank <= next_bank(read_bank);
                        read_state <= WAIT_BANK;
                    end
                end
                default: read_state <= WAIT_BANK;
            endcase
        end
    end
endmodule
