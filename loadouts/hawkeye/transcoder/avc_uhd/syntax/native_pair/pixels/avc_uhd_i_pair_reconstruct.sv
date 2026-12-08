// Reconstruct row-aligned native I16/I8 macroblocks in order, with a retained Y/Cb/Cr right edge.
module avc_uhd_i_pair_reconstruct (
    input logic clk, reset, slice_start,
    input logic header_valid,
    output logic header_ready,
    input logic [15:0] header_address,
    input logic header_transform_8x8,
    input logic [1:0] header_i16_mode, header_chroma_mode,
    input logic [63:0] header_luma_modes,
    input logic [5:0] header_qp,
    input logic signed [6:0] cb_offset, cr_offset,
    input logic [127:0] i16_weights, cb_weights, cr_weights,
    input logic [511:0] i8_weights,
    input logic block_valid,
    output logic block_ready,
    input logic [4:0] block_index,
    input logic block_last, block_error,
    input logic [1023:0] block_levels,
    output logic pixels_valid,
    input logic pixels_ready,
    output logic [15:0] pixels_address,
    output logic [1:0] pixels_plane,
    output logic [3:0] pixels_x, pixels_y,
    output logic pixels_size8,
    output logic [511:0] pixels,
    output logic pixels_last, pixels_error,
    output logic idle
);
    // Chroma QP for QPi=30..51, indexed in reverse packed order.
    localparam logic [131:0] QPC_HIGH = {
        6'd39, 6'd39, 6'd39, 6'd39, 6'd38, 6'd38, 6'd38, 6'd37, 6'd37, 6'd37, 6'd36,
        6'd36, 6'd35, 6'd35, 6'd34, 6'd34, 6'd33, 6'd32, 6'd32, 6'd31, 6'd30, 6'd29
    };

    typedef enum logic [1:0] {HEADER, LUMA, CHROMA, DISCARD} phase_t;
    phase_t phase;
    logic active_i8, left_available, new_mb, supported_modes, failed, coefficients_retired;
    logic [5:0] saved_qp;
    logic [1:0] saved_i16_mode, saved_chroma_mode;
    logic [127:0] left_y, saved_left_y;
    logic [63:0] left_chroma[2], saved_left_chroma[2];
    logic i8_ready, i8_in_ready, i8_valid, i8_last, i8_error;
    logic i16_ready, i16_in_ready, i16_valid, i16_last, i16_error;
    logic c_ready, c_in_ready, c_valid, c_last, c_error;
    logic [1:0] i8_index;
    logic [3:0] i16_index, i16_input_index, c_input_index;
    logic [2:0] c_index;
    logic [511:0] i8_pixels;
    logic [127:0] i16_pixels, c_pixels, i16_prediction, c_prediction;
    logic is_i16_dc, incoming_chroma;
    logic chroma_lower_half;
    logic [3:0] luma_input_y;
    logic [2:0] chroma_input_y;
    logic [7:0] y_dc, c_dc;
    logic [63:0] chroma_edge;

    function automatic logic [5:0] chroma_qp(input logic [5:0] qpy, input logic signed [6:0] offset);
        logic signed [7:0] sum;
        sum = $signed({2'b0, qpy}) + 8'(offset);
        if (sum <= 0) return 0;
        if (sum >= 51) return 39;
        if (sum < 30) return sum[5:0];
        return QPC_HIGH[6*(int'(sum)-30)+:6];
    endfunction

    function automatic logic [7:0] mean_y(input logic [127:0] edge_data);
        logic [11:0] sum;
        sum = 8;
        for (int row = 0; row < 16; row++) sum += 12'(edge_data[8*row+:8]);
        return 8'(sum >> 4);
    endfunction

    function automatic logic [7:0] mean_c(input logic [31:0] edge_data);
        logic [9:0] sum;
        sum = 2;
        for (int row = 0; row < 4; row++) sum += 10'(edge_data[8*row+:8]);
        return 8'(sum >> 2);
    endfunction

    assign idle = phase == HEADER;
    assign header_ready = !reset && idle && c_ready && (header_transform_8x8 ? i8_ready : i16_ready);
    assign new_mb = header_valid && header_ready;
    assign supported_modes = (header_transform_8x8 || header_i16_mode == 2 ||
                              (header_i16_mode == 1 && left_available)) &&
                             (header_chroma_mode == 0 || (header_chroma_mode == 1 && left_available));
    assign is_i16_dc = !active_i8 && block_index == 0;
    assign incoming_chroma = block_index >= (active_i8 ? 5'd4 : 5'd17);
    assign block_ready = !reset && (phase == DISCARD || (phase == CHROMA && c_in_ready) ||
                         (phase == LUMA && !incoming_chroma &&
                          (active_i8 ? i8_in_ready : is_i16_dc ? i16_ready : i16_in_ready)));
    assign i16_input_index = 4'(block_index - 5'd1);
    assign c_input_index = 4'(block_index - (active_i8 ? 5'd4 : 5'd17) - 5'd2);
    assign chroma_lower_half = c_input_index[1];
    assign luma_input_y = {i16_input_index[3], i16_input_index[1], 2'b00};
    assign chroma_input_y = {chroma_lower_half, 2'b00};
    assign y_dc = left_available ? mean_y(saved_left_y) : 8'd128;
    assign chroma_edge = saved_left_chroma[c_input_index[2]];
    assign c_dc = !left_available ? 8'd128 :
                  mean_c(chroma_lower_half ? chroma_edge[63:32] : chroma_edge[31:0]);
    // On the first slice row, horizontal prediction copies the corresponding left sample.
    // DC uses the whole luma edge or the corresponding chroma edge half.
    for (genvar row = 0; row < 4; row++) begin : predict_rows
        assign i16_prediction[32*row+:32] =
            {4{saved_i16_mode == 1 ? saved_left_y[8*(int'(luma_input_y)+row)+:8] : y_dc}};
        assign c_prediction[32*row+:32] =
            {4{saved_chroma_mode == 1 ? chroma_edge[8*(int'(chroma_input_y)+row)+:8] : c_dc}};
    end

    assign pixels_valid = !reset && (failed || (phase == LUMA && (active_i8 ? i8_valid : i16_valid)) ||
                                     (phase == CHROMA && c_valid));
    assign pixels_plane = phase == CHROMA ? 2'd1 + {1'b0, c_index[2]} : 2'd0;
    assign pixels_size8 = phase == LUMA && active_i8;
    assign pixels_x = phase == CHROMA ? {1'b0, c_index[0], 2'b00} :
                      active_i8 ? {i8_index[0], 3'b000} : {i16_index[2], i16_index[0], 2'b00};
    assign pixels_y = phase == CHROMA ? {1'b0, c_index[1], 2'b00} :
                      active_i8 ? {i8_index[1], 3'b000} : {i16_index[3], i16_index[1], 2'b00};
    assign pixels = phase == CHROMA ? {384'd0, c_pixels} : active_i8 ? i8_pixels : {384'd0, i16_pixels};
    assign pixels_error = failed || (phase == CHROMA ? c_error : active_i8 ? i8_error : i16_error);
    assign pixels_last = pixels_error || (phase == CHROMA && c_last);

    avc_uhd_intra8_left_luma i8 (
        .clk, .reset(reset || slice_start || phase == DISCARD), .start_valid(new_mb && header_transform_8x8 && supported_modes),
        .start_ready(i8_ready), .qp(header_qp), .weights(i8_weights), .external_left_available(left_available),
        .external_left(left_y), .modes({header_luma_modes[43:40], header_luma_modes[35:32],
                                      header_luma_modes[11:8], header_luma_modes[3:0]}),
        .residual_valid(block_valid && phase == LUMA && active_i8 && !incoming_chroma), .residual_ready(i8_in_ready),
        .residual_error(block_error), .residual_levels(block_levels),
        .out_valid(i8_valid), .out_ready(phase == LUMA && active_i8 && pixels_ready),
        .out_index(i8_index), .pixels(i8_pixels), .out_last(i8_last), .out_error(i8_error)
    );
    avc_uhd_i16_luma_reconstruct i16 (
        .clk, .reset(reset || slice_start || phase == DISCARD), .start_valid(block_valid && phase == LUMA && is_i16_dc && !block_error),
        .start_ready(i16_ready), .qp(saved_qp), .weights(i16_weights), .dc_levels(block_levels[255:0]),
        .ac_valid(block_valid && phase == LUMA && !active_i8 && !is_i16_dc && !incoming_chroma),
        .ac_ready(i16_in_ready), .ac_error(block_error), .ac_levels(block_levels[255:16]), .prediction(i16_prediction),
        .out_valid(i16_valid), .out_ready(phase == LUMA && !active_i8 && pixels_ready),
        .out_index(i16_index), .pixels(i16_pixels), .out_last(i16_last), .out_error(i16_error)
    );
    avc_uhd_i16_chroma_reconstruct chroma (
        .clk, .reset(reset || slice_start || phase == DISCARD), .start_valid(new_mb && supported_modes), .start_ready(c_ready),
        .cb_qp(chroma_qp(header_qp, cb_offset)), .cr_qp(chroma_qp(header_qp, cr_offset)), .cb_weights, .cr_weights,
        .in_valid(block_valid && phase == CHROMA), .in_ready(c_in_ready), .in_error(block_error),
        .in_levels(block_levels[255:0]), .prediction(c_prediction),
        .out_valid(c_valid), .out_ready(phase == CHROMA && pixels_ready),
        .out_index(c_index), .pixels(c_pixels), .out_last(c_last), .out_error(c_error)
    );

    always_ff @(posedge clk) begin
        if (reset || slice_start) begin
            phase <= HEADER;
            left_available <= 0;
            failed <= 0;
            coefficients_retired <= 0;
        end else begin
            if (new_mb) begin
                phase <= LUMA;
                failed <= !supported_modes;
                pixels_address <= header_address;
                active_i8 <= header_transform_8x8;
                saved_qp <= header_qp;
                saved_left_y <= left_y;
                saved_left_chroma <= left_chroma;
                coefficients_retired <= 0;
                saved_i16_mode <= header_i16_mode;
                saved_chroma_mode <= header_chroma_mode;
            end
            if (block_valid && block_ready) begin
                if (block_last) coefficients_retired <= 1;
                if (phase == DISCARD && block_last) phase <= HEADER;
                if (phase == LUMA && is_i16_dc && block_error) failed <= 1;
            end
            if (pixels_valid && pixels_ready) begin
                if (pixels_error) begin
                    failed <= 0;
                    phase <= coefficients_retired ? HEADER : DISCARD;
                end else if (phase == LUMA && (active_i8 ? i8_last : i16_last)) begin
                    phase <= CHROMA;
                end else if (phase == CHROMA && c_last) begin
                    left_available <= 1;
                    phase <= HEADER;
                end
                if (!pixels_error && phase == LUMA) begin
                    if (active_i8 && i8_index[0])
                        for (int row = 0; row < 8; row++)
                            left_y[8*(8*int'(i8_index[1])+row)+:8] <= i8_pixels[64*row+56+:8];
                    if (!active_i8 && (&{i16_index[2], i16_index[0]}))
                        for (int row = 0; row < 4; row++)
                            left_y[8*(int'(pixels_y)+row)+:8] <= i16_pixels[32*row+24+:8];
                end
                if (!pixels_error && phase == CHROMA && c_index[0])
                    for (int row = 0; row < 4; row++)
                        left_chroma[c_index[2]][8*(int'(pixels_y)+row)+:8] <= c_pixels[32*row+24+:8];
            end
        end
    end
endmodule
