// Prepared I420 slot -> cropped 1080p Baseline Annex B IDR, one picture in flight.
// LPDDR refills arrive as visible Y, Cb, Cr words. The row cache handles bottom
// padding, and DMA output publication waits for the encoded-result fence.
module avc_prepared_full_intra #(
    parameter int WIDTH = 1920,
    parameter int HEIGHT = 1080,
    parameter int TAG_BITS = 32,
    parameter int SCAN_LANES = 4,
    parameter int RESULT_BYTES = 192 * 1024,
    parameter int SPS_PPS_BYTES = 22,
    parameter logic [SPS_PPS_BYTES*8-1:0] SPS_PPS = 176'h0000000167420028da01e0089f950000000168ce3c80,
    localparam int MB_COLUMNS = WIDTH / 16,
    localparam int MB_ROWS = (HEIGHT + 15) / 16,
    localparam int COLUMN_BITS = MB_COLUMNS > 1 ? $clog2(MB_COLUMNS) : 1,
    localparam int ROW_BITS = $clog2(MB_ROWS + 1),
    localparam int ROW_ADDRESS_BITS = $clog2(WIDTH * 6)
) (
    input  logic clk, reset,
    input  logic start_valid,
    output logic start_ready,
    input  logic start_slot,
    input  logic [TAG_BITS-1:0] start_tag,

    output logic fetch_req_valid,
    input  logic fetch_req_ready,
    output logic fetch_slot,
    output logic [ROW_BITS-1:0] fetch_row,
    output logic [4:0] fetch_y_lines,
    input  logic fetch_valid,
    output logic fetch_ready,
    input  logic [31:0] fetch_word,
    input  logic fetch_last, fetch_error,

    // Bytes are tentative until report_valid and report_good. In particular,
    // pulsing abort lets the writer discard any byte it had not accepted.
    output logic byte_valid, byte_last,
    input  logic byte_ready,
    output logic [7:0] byte_data,
    input  logic output_fence_valid, output_fence_good,
    output logic output_fence_ready,
    input  logic cancel,
    output logic abort_valid,
    input  logic abort_ready,
    output logic report_valid, report_good, report_slot,
    output logic [TAG_BITS-1:0] report_tag,
    input  logic report_ready
);
    localparam int Y_COLUMNS = WIDTH / 4;
    localparam int C_COLUMNS = WIDTH / 8;
    localparam int Y_BITS = $clog2(Y_COLUMNS);
    localparam int C_BITS = $clog2(C_COLUMNS);
    localparam int Y_WORDS = WIDTH * 4;
    localparam int C_WORDS = WIDTH;
    localparam int PREFIX_BITS = SPS_PPS_BYTES > 1 ? $clog2(SPS_PPS_BYTES) : 1;
    localparam int SIZE_BITS = $clog2(RESULT_BYTES + 1);

    if (WIDTH < 16 || WIDTH % 16 != 0 || HEIGHT < 2 || HEIGHT % 2 != 0 ||
        RESULT_BYTES < SPS_PPS_BYTES || SPS_PPS_BYTES < 1)
        initial $fatal(1, "Expected valid progressive I420 geometry and output capacity");

    typedef enum logic [4:0] {
        IDLE, PARAMETERS, SLICE_START, LEASE_BAND, MACROBLOCK, PREPARE_CHROMA,
        PREPARE_BLOCK, READ_BLOCK, EVALUATE_BLOCK, EVALUATE_DC, EVALUATE_AC,
        ENTROPY_START, ENTROPY_WAIT, RELEASE_BAND, FINISH_SLICE, WAIT_SLICE,
        WAIT_FENCE, WAIT_REPORT, ABORTED
    } state_t;
    state_t state;

    logic cache_start_ready, cache_fence_ready;
    logic row_valid, row_ready, row_done_valid, row_done_ready;
    logic [ROW_BITS-1:0] row_number, band;
    logic read_valid, read_ready, read_rsp_valid, read_rsp_ready;
    logic [ROW_ADDRESS_BITS-1:0] read_address;
    logic [31:0] read_rsp_word;
    logic [2:0] read_issue, read_return;
    logic [127:0] source_samples, reconstruction;

    logic [COLUMN_BITS-1:0] mb_column;
    logic [3:0] luma_block;
    logic [1:0] plane, chroma_block;
    logic [Y_BITS-1:0] luma_x;
    logic [C_BITS-1:0] chroma_x, chroma_pair_x;
    logic [1:0] local_y;
    logic chroma_store, has_top, has_left, count_has_top, count_has_left;
    logic [4:0] left_coeff_count, top_coeff_count;
    logic [31:0] y_top_pixels [0:Y_COLUMNS-1], y_left_pixels [0:3];
    logic [31:0] c_top_pixels [0:1][0:C_COLUMNS-1], c_left_pixels [0:1][0:1];
    logic [4:0] y_top_count [0:Y_COLUMNS-1], y_left_count [0:3];
    logic [4:0] c_top_count [0:1][0:C_COLUMNS-1], c_left_count [0:1][0:1];

    logic [63:0] predictor_top, predictor_left;
    logic [31:0] predictions, chroma_predictions [0:1];
    logic [7:0] block_prediction, reconstruction_prediction;
    logic [191:0] forward_levels, chroma_levels [0:1][0:3];
    logic [191:0] reconstruction_levels, entropy_levels;
    logic signed [15:0] transformed_dc, reconstruction_dc;
    logic [63:0] chroma_dc_input, chroma_dc_output [0:1], inverse_dc;
    logic [47:0] dc_levels;
    logic [1:0] entropy_kind;
    logic entropy_ready, entropy_valid, entropy_bit_ready, entropy_bit, entropy_done;
    logic [4:0] entropy_count;

    logic idr_pic_id, codec_reset, capacity_reached, overflow;
    logic [PREFIX_BITS-1:0] parameter_byte;
    logic [SIZE_BITS-1:0] byte_count;
    logic slice_start_ready, macroblock_ready, finish_ready;
    logic slice_valid, slice_last, slice_ready;
    logic [7:0] slice_data;

    wire [31:0] right_edge = {reconstruction[127:120], reconstruction[95:88],
                               reconstruction[63:56], reconstruction[31:24]};
    wire picture_accept = start_valid && start_ready;
    assign start_ready = !reset && !cancel && state == IDLE && cache_start_ready;
    assign row_ready = state == LEASE_BAND && !abort_valid;
    assign row_done_valid = state == RELEASE_BAND && !abort_valid;
    assign read_valid = state == READ_BLOCK && read_issue < 4 && !abort_valid;
    assign read_rsp_ready = state == READ_BLOCK || abort_valid || state == ABORTED;
    assign output_fence_ready = state == WAIT_FENCE && cache_fence_ready;

    assign codec_reset = reset || abort_valid || state == ABORTED;
    assign capacity_reached = byte_count == SIZE_BITS'(RESULT_BYTES);
    assign overflow = !codec_reset && capacity_reached && (state == PARAMETERS || slice_valid);
    assign byte_valid = !codec_reset && !capacity_reached && (state == PARAMETERS || slice_valid);
    assign byte_last = byte_valid && state != PARAMETERS && slice_last;
    assign byte_data = state == PARAMETERS ? SPS_PPS[SPS_PPS_BYTES*8 - 1 - 8*parameter_byte -: 8] :
                                              slice_data;
    assign slice_ready = !codec_reset && !capacity_reached && state != PARAMETERS && byte_ready;

    // Intra order is four 8x8 groups in raster order, each with four 4x4 blocks.
    assign luma_x = Y_BITS'(4 * int'(mb_column) + int'({luma_block[2], luma_block[0]}));
    assign chroma_pair_x = C_BITS'(2 * int'(mb_column));
    assign chroma_x = chroma_pair_x + C_BITS'(chroma_block[0]);
    assign chroma_store = plane[1];
    assign local_y = plane == 0 ? {luma_block[3], luma_block[1]} : {1'b0, chroma_block[1]};
    assign read_address = plane == 0 ?
        ROW_ADDRESS_BITS'((4 * int'(local_y) + int'(read_issue)) * Y_COLUMNS + int'(luma_x)) :
        ROW_ADDRESS_BITS'((plane == 1 ? Y_WORDS : Y_WORDS + C_WORDS) +
                          (4 * int'(local_y) + int'(read_issue)) * C_COLUMNS + int'(chroma_x));

    always_comb begin
        count_has_top = band != 0 || local_y != 0;
        count_has_left = plane == 0 ? luma_x != 0 : chroma_x != 0;
        if (plane == 0) begin
            has_top = count_has_top;
            has_left = count_has_left;
            predictor_top = {32'd0, y_top_pixels[luma_x]};
            predictor_left = {32'd0, y_left_pixels[local_y]};
            top_coeff_count = count_has_top ? y_top_count[luma_x] : 5'd0;
            left_coeff_count = count_has_left ? y_left_count[local_y] : 5'd0;
            reconstruction_levels = forward_levels;
            reconstruction_prediction = block_prediction;
            reconstruction_dc = 0;
        end else begin
            has_top = band != 0;
            has_left = mb_column != 0;
            predictor_top = {c_top_pixels[chroma_store][chroma_pair_x + 1'b1],
                             c_top_pixels[chroma_store][chroma_pair_x]};
            predictor_left = {c_left_pixels[chroma_store][1], c_left_pixels[chroma_store][0]};
            top_coeff_count = count_has_top ? c_top_count[chroma_store][chroma_x] : 5'd0;
            left_coeff_count = count_has_left ? c_left_count[chroma_store][local_y[0]] : 5'd0;
            reconstruction_levels = chroma_levels[chroma_store][chroma_block];
            reconstruction_prediction = chroma_predictions[chroma_store][8 * chroma_block +: 8];
            reconstruction_dc = chroma_dc_output[chroma_store][16 * chroma_block +: 16];
        end
    end

    avc_prepared_row_cache #(.WIDTH(WIDTH), .HEIGHT(HEIGHT), .TAG_BITS(TAG_BITS)) rows (
        .clk, .reset, .start_valid(picture_accept), .start_ready(cache_start_ready), .start_slot, .start_tag,
        .fetch_req_valid, .fetch_req_ready, .fetch_slot, .fetch_row, .fetch_y_lines,
        .fetch_valid, .fetch_ready, .fetch_word, .fetch_last, .fetch_error,
        .row_valid, .row_ready, .row_number, .read_valid, .read_ready, .read_address,
        .read_rsp_valid, .read_rsp_ready, .read_rsp_word, .row_done_valid, .row_done_ready,
        .fence_valid(output_fence_valid && state == WAIT_FENCE), .fence_good(output_fence_good),
        .fence_ready(cache_fence_ready), .cancel(cancel || overflow), .abort_valid, .abort_ready,
        .report_valid, .report_good, .report_slot, .report_tag, .report_ready
    );
    avc_intra_dc_predict predict_pixels (
        .top_available(has_top), .left_available(has_left),
        .top(predictor_top), .left(predictor_left), .predicted(predictions)
    );
    avc_intra_forward_qp26 transform (
        .samples(source_samples), .predicted(block_prediction), .levels(forward_levels), .dc(transformed_dc)
    );
    avc_intra_reconstruct_qp26 reconstruct (
        .levels(reconstruction_levels), .predicted(reconstruction_prediction), .chroma(plane != 0),
        .chroma_dc(reconstruction_dc), .samples(reconstruction)
    );
    avc_intra_chroma_dc_qp26 transform_chroma_dc (
        .transformed_dc(chroma_dc_input), .levels(dc_levels), .inverse_dc(inverse_dc)
    );
    cavlc_residual_core #(.SCAN_LANES(SCAN_LANES)) residual (
        .clk, .reset(codec_reset), .block_valid(state == ENTROPY_START), .block_ready(entropy_ready),
        .block_kind(entropy_kind), .coefficients(entropy_levels),
        .left_available(entropy_kind != 2 && count_has_left), .left_total_coeff(left_coeff_count),
        .above_available(entropy_kind != 2 && count_has_top), .above_total_coeff(top_coeff_count),
        .bit_valid(entropy_valid), .bit_ready(entropy_bit_ready), .bit_data(entropy_bit),
        .done(entropy_done), .done_ready(state == ENTROPY_WAIT), .total_coeff(entropy_count)
    );
    avc_intra_slice_pack slice (
        .clk, .reset(codec_reset), .start_valid(state == SLICE_START), .start_ready(slice_start_ready),
        .idr_pic_id, .macroblock_valid(state == MACROBLOCK), .macroblock_ready,
        .residual_valid(entropy_valid), .residual_bit(entropy_bit), .residual_ready(entropy_bit_ready),
        .finish_valid(state == FINISH_SLICE), .finish_ready,
        .out_valid(slice_valid), .out_last(slice_last), .out_ready(slice_ready), .out_data(slice_data)
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            idr_pic_id <= 0;
            plane <= 0;
            band <= 0;
            mb_column <= 0;
            luma_block <= 0;
            chroma_block <= 0;
            parameter_byte <= 0;
            byte_count <= 0;
        end else if (report_valid && report_ready) begin
            if (report_good) idr_pic_id <= !idr_pic_id;
            state <= IDLE;
        end else if (abort_valid) begin
            state <= ABORTED;
        end else begin
            if (byte_valid && byte_ready) byte_count <= byte_count + 1'b1;
            case (state)
                IDLE: if (picture_accept) begin
                    parameter_byte <= 0;
                    byte_count <= 0;
                    state <= PARAMETERS;
                end
                PARAMETERS: if (byte_valid && byte_ready) begin
                    parameter_byte <= parameter_byte + 1'b1;
                    if (parameter_byte == PREFIX_BITS'(SPS_PPS_BYTES - 1)) state <= SLICE_START;
                end
                SLICE_START: if (slice_start_ready) state <= LEASE_BAND;
                LEASE_BAND: if (row_valid && row_ready) begin
                    band <= row_number;
                    mb_column <= 0;
                    state <= MACROBLOCK;
                end
                MACROBLOCK: if (macroblock_ready) begin
                    luma_block <= 0;
                    plane <= 0;
                    state <= PREPARE_BLOCK;
                end
                PREPARE_CHROMA: begin
                    chroma_predictions[chroma_store] <= predictions;
                    chroma_block <= 0;
                    state <= PREPARE_BLOCK;
                end
                PREPARE_BLOCK: begin
                    block_prediction <= plane == 0 ? predictions[7:0] :
                                        chroma_predictions[chroma_store][8 * chroma_block +: 8];
                    read_issue <= 0;
                    read_return <= 0;
                    state <= READ_BLOCK;
                end
                READ_BLOCK: begin
                    if (read_valid && read_ready) read_issue <= read_issue + 1'b1;
                    if (read_rsp_valid && read_rsp_ready) begin
                        source_samples[32 * read_return +: 32] <= read_rsp_word;
                        read_return <= read_return + 1'b1;
                        if (read_return == 3) state <= EVALUATE_BLOCK;
                    end
                end
                EVALUATE_BLOCK: begin
                    if (plane == 0) begin
                        y_top_pixels[luma_x] <= reconstruction[127:96];
                        y_left_pixels[local_y] <= right_edge;
                        entropy_kind <= 0;
                        entropy_levels <= forward_levels;
                        state <= ENTROPY_START;
                    end else begin
                        chroma_dc_input[16 * chroma_block +: 16] <= transformed_dc;
                        chroma_levels[chroma_store][chroma_block] <= forward_levels;
                        chroma_block <= chroma_block + 1'b1;
                        state <= (&chroma_block) ? EVALUATE_DC : PREPARE_BLOCK;
                    end
                end
                EVALUATE_DC: begin
                    chroma_dc_output[chroma_store] <= inverse_dc;
                    entropy_kind <= 2;
                    entropy_levels <= {144'd0, dc_levels};
                    state <= ENTROPY_START;
                end
                EVALUATE_AC: begin
                    if (chroma_block[1]) c_top_pixels[chroma_store][chroma_x] <= reconstruction[127:96];
                    if (chroma_block[0]) c_left_pixels[chroma_store][local_y[0]] <= right_edge;
                    entropy_kind <= 1;
                    entropy_levels <= {12'd0, reconstruction_levels[191:12]};
                    state <= ENTROPY_START;
                end
                ENTROPY_START: if (entropy_ready) state <= ENTROPY_WAIT;
                ENTROPY_WAIT: if (entropy_done) begin
                    case (entropy_kind)
                        0: begin
                            y_top_count[luma_x] <= entropy_count;
                            y_left_count[local_y] <= entropy_count;
                            luma_block <= luma_block + 1'b1;
                            if (&luma_block) plane <= 1;
                            state <= (&luma_block) ? PREPARE_CHROMA : PREPARE_BLOCK;
                        end
                        2: begin
                            plane <= plane == 1 ? 2'd2 : 2'd1;
                            chroma_block <= 0;
                            state <= plane == 1 ? PREPARE_CHROMA : EVALUATE_AC;
                        end
                        default: begin
                            c_top_count[chroma_store][chroma_x] <= entropy_count;
                            c_left_count[chroma_store][local_y[0]] <= entropy_count;
                            chroma_block <= chroma_block + 1'b1;
                            if ((&chroma_block) && plane == 2) begin
                                if (mb_column == COLUMN_BITS'(MB_COLUMNS - 1)) state <= RELEASE_BAND;
                                else begin
                                    mb_column <= mb_column + 1'b1;
                                    state <= MACROBLOCK;
                                end
                            end else begin
                                if (&chroma_block) plane <= 2;
                                state <= EVALUATE_AC;
                            end
                        end
                    endcase
                end
                RELEASE_BAND: if (row_done_ready)
                    state <= band == ROW_BITS'(MB_ROWS - 1) ? FINISH_SLICE : LEASE_BAND;
                FINISH_SLICE: if (finish_ready) state <= WAIT_SLICE;
                WAIT_SLICE: if (byte_valid && byte_ready && byte_last) state <= WAIT_FENCE;
                WAIT_FENCE: if (output_fence_valid && output_fence_ready) state <= WAIT_REPORT;
                default: ;
            endcase
        end
    end
endmodule
