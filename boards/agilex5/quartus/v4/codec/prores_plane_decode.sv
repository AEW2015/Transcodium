// One ProRes 4:2:2 slice component per job. The descriptor comes from the
// trusted structural parser, including the checked quantizer and weight matrix.
// Bank ownership changes only after the entropy result, so an invalid component
// cannot release a pixel. Accept the next job while the previous one renders.
module prores_plane_decode #(
    parameter int BANK_LOG2 = 2
) (
    input  logic clk, rst,
    input  logic start_valid,
    output logic start_ready,
    input  logic [2:0] log2_blocks,
    input  logic [7:0] quant_index,
    input  logic [511:0] matrix,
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
    localparam int BANKS = 1 << BANK_LOG2;
    typedef enum logic [1:0] {EMPTY, FILLING, SEALED} bank_t;
    typedef enum logic {WAIT_BANK, READ_ROWS} read_state_t;
    bank_t owner [BANKS];
    read_state_t read_state;
    logic [BANK_LOG2-1:0] write_bank, read_bank;
    logic vlc_ready, vlc_result, vlc_coeff_valid;
    logic [2:0] vlc_status, bank_status [BANKS];
    logic [10:0] vlc_coeff_index;
    logic signed [15:0] vlc_coeff_value;
    logic [2:0] bank_log2 [BANKS];
    logic [9:0] bank_scale [BANKS];
    logic [511:0] bank_matrix [BANKS];
    logic [4:0] block_index;
    logic [5:0] frequency_index, raster_index;
    logic [BANK_LOG2+7:0] write_address, read_address;
    logic [8:0] rows_issued, columns_retired, rows_total;
    logic stage0_valid, stage1_valid, stage2_valid;
    logic idct_ready, idct_valid, idct_out_ready, advance, read_enable;
    logic [127:0] weighted;
    logic [2:0] report_read, report_write;
    logic [3:0] report_used;
    logic [11:0] report_fifo [8];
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

    prores_coefficients entropy (
        .clk, .rst, .start_valid(start_valid && start_ready), .start_ready(vlc_ready),
        .log2_blocks, .in_valid, .in_ready, .in_word, .in_bytes, .in_last,
        .coeff_valid(vlc_coeff_valid), .coeff_ready(1'b1), .coeff_index(vlc_coeff_index),
        .coeff_value(vlc_coeff_value), .done_valid(vlc_result), .done_ready(1'b1), .done_status(vlc_status)
    );

    assign block_index = vlc_coeff_index[4:0] & ((5'd1 << bank_log2[write_bank]) - 5'd1);
    assign frequency_index = 6'(vlc_coeff_index >> bank_log2[write_bank]);
    assign raster_index = RASTER[frequency_index];
    assign write_address = {write_bank, block_index, raster_index[5:3]};
    assign read_address = {read_bank, rows_issued[7:0]};
    assign rows_total = 9'd8 << bank_log2[read_bank];

    assign advance = !stage2_valid || idct_ready;
    assign read_enable = !rst && advance && read_state == READ_ROWS;
    assign idct_out_ready = reports_pending && done_status == 0 && !plane_retired && pixel_ready;
    assign pixel_valid = idct_valid && reports_pending && done_status == 0 && !plane_retired;
    assign pixel_block = columns_retired[7:3];
    assign pixel_plane_last = pixel_valid && columns_retired + 9'd1 == report_rows;

    prores_idct8x8 transform (
        .clk, .rst, .in_valid(stage2_valid), .in_ready(idct_ready), .in_weighted(weighted),
        .out_valid(idct_valid), .out_ready(idct_out_ready), .out_samples(pixels), .out_col(pixel_col),
        .out_last()
    );

    for (genvar col = 0; col < 8; col++) begin : coefficient_bank
        // Each column has independent synchronous-read storage. Tags clear on
        // a new plane; untouched coefficient locations are logically zero.
        logic [15:0] coeff_memory [256*BANKS];
        logic [255:0] present [BANKS];
        logic [15:0] stage0_coeff, stage1_coeff;
        logic stage0_present;
        logic [7:0] stage0_weight;
        logic [9:0] stage0_scale;
        logic [15:0] stage1_weight;
        logic signed [31:0] full_product;
        assign full_product = $signed(stage1_coeff) * $signed(stage1_weight);
        always_ff @(posedge clk) begin
            if (vlc_coeff_valid && raster_index[2:0] == 3'(col)) begin
                coeff_memory[write_address] <= vlc_coeff_value;
                present[write_bank][write_address[7:0]] <= 1'b1;
            end
            if (start_valid && start_ready)
                present[write_bank] <= 256'd0;
            if (read_enable) begin
                stage0_coeff <= coeff_memory[read_address];
                stage0_present <= present[read_bank][read_address[7:0]];
                stage0_weight <= bank_matrix[read_bank][64*rows_issued[2:0] + 8*col +: 8];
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
                owner[write_bank] <= FILLING;
                bank_log2[write_bank] <= log2_blocks;
                bank_matrix[write_bank] <= matrix;
                bank_scale[write_bank] <= quant_index <= 8'd128 ? {2'd0, quant_index}
                                                              : {quant_index, 2'b0} - 10'd384;
            end
            if (vlc_result) begin
                owner[write_bank] <= SEALED;
                bank_status[write_bank] <= vlc_status;
                write_bank <= write_bank + 1'b1;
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
                        read_bank <= read_bank + 1'b1;
                    end
                end
                READ_ROWS: if (read_enable) begin
                    rows_issued <= rows_issued + 9'd1;
                    if (rows_issued + 9'd1 == rows_total) begin
                        owner[read_bank] <= EMPTY;
                        read_bank <= read_bank + 1'b1;
                        read_state <= WAIT_BANK;
                    end
                end
                default: read_state <= WAIT_BANK;
            endcase
        end
    end
endmodule
