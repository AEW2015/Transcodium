// Baseline sequential JPEG, one 8-bit grayscale component and one scan.
// Supply padded 8x8 blocks in raster order. Each block is in row-major order.
module jpeg_gray_encoder #(
    parameter int MAC_LANES = 1
) (
    input  logic        clk, rst,
    input  logic        frame_valid,
    output logic        frame_ready, frame_error,
    input  logic [15:0] width, height,
    input  logic [2:0]  quant_shift,
    input  logic        sample_valid,
    output logic        sample_ready,
    input  logic [7:0]  sample,
    output logic        byte_valid,
    input  logic        byte_ready,
    output logic [7:0]  byte_data,
    output logic        byte_last
);
    typedef enum logic [2:0] {IDLE, HEADER, BLOCK, FLUSH, DRAIN, EOI} state_t;
    state_t state;
    logic [15:0] frame_width, frame_height;
    logic [12:0] block_x, block_y, last_x, last_y;
    logic [2:0] frame_quant_shift;
    logic [8:0] header_index;
    logic [3:0] ac_table_run, ac_table_size;
    logic [7:0] header_byte;
    logic emit_eoi_second, entropy_phase;
    logic dct_sample_ready, coefficient_valid, coefficient_ready;
    logic signed [11:0] coefficient, previous_dc;
    logic [5:0] coefficient_index, zero_run;
    logic signed [12:0] encoded_value;
    logic [12:0] magnitude, amplitude;
    logic [3:0] category;
    logic [7:0] ac_code;
    logic [19:0] chunk_bits;
    logic [4:0] chunk_count;
    logic chunk_valid, chunk_ready, flush_ready, flushed, scan_valid;
    logic [7:0] scan_byte;

    jpeg_dct8x8 #(.MAC_LANES(MAC_LANES)) dct (
        .clk, .rst, .quant_shift(frame_quant_shift),
        .sample_valid(state == BLOCK && sample_valid), .sample_ready(dct_sample_ready),
        .sample, .coefficient_valid, .coefficient_ready, .coefficient, .coefficient_index
    );
    jpeg_entropy_bytes entropy (
        .clk, .rst, .chunk_valid, .chunk_ready, .chunk_bits, .chunk_count,
        .flush_valid(state == FLUSH), .flush_ready, .done(flushed),
        .byte_valid(scan_valid), .byte_ready(entropy_phase && byte_ready), .byte_data(scan_byte)
    );

    assign frame_ready = !rst && state == IDLE;
    assign sample_ready = !rst && state == BLOCK && dct_sample_ready;
    assign entropy_phase = state == BLOCK || state == FLUSH || state == DRAIN;
    assign byte_valid = !rst && (state == HEADER || state == EOI || (entropy_phase && scan_valid));
    assign byte_data = state == HEADER ? header_byte :
                       state == EOI ? (emit_eoi_second ? 8'hd9 : 8'hff) : scan_byte;
    assign byte_last = byte_valid && state == EOI && emit_eoi_second;

    always_comb begin
        // One length-4 DC code for each category 0..11. AC uses length-8
        // codes in the order EOB, (run,size) in increasing order, ZRL.
        header_byte = 0;
        case (header_index)
            0, 2, 71, 84, 296: header_byte = 8'hff;
            1: header_byte = 8'hd8;          // SOI
            3: header_byte = 8'hdb;          // DQT
            5: header_byte = 8'd67;
            72: header_byte = 8'hc0;         // SOF0
            74: header_byte = 8'd11;
            75: header_byte = 8'd8;
            76: header_byte = frame_height[15:8];
            77: header_byte = frame_height[7:0];
            78: header_byte = frame_width[15:8];
            79: header_byte = frame_width[7:0];
            80, 81, 300, 301: header_byte = 8'd1;
            82: header_byte = 8'h11;
            85: header_byte = 8'hc4;         // DHT
            87: header_byte = 8'd210;
            92: header_byte = 8'd12;
            117: header_byte = 8'h10;
            125: header_byte = 8'd162;
            295: header_byte = 8'hf0;
            297: header_byte = 8'hda;        // SOS
            299: header_byte = 8'd8;
            304: header_byte = 8'd63;
            default: begin
                if (header_index >= 7 && header_index <= 70)
                    header_byte = 8'd1 << frame_quant_shift;
                else if (header_index >= 105 && header_index <= 116)
                    header_byte = 8'(header_index - 9'd105);
                else if (header_index >= 135 && header_index <= 294)
                    header_byte = {ac_table_run, ac_table_size};
            end
        endcase
    end

    always_comb begin
        encoded_value = coefficient_index == 0 ?
                        13'(coefficient) - 13'(previous_dc) : 13'(coefficient);
        magnitude = encoded_value < 0 ? $unsigned(-encoded_value) : $unsigned(encoded_value);
        category = 0;
        for (int index = 0; index < 13; index++)
            if (magnitude[index])
                category = 4'(index + 1);
        amplitude = encoded_value < 0 ? ((13'd1 << category) - 13'd1) - magnitude : magnitude;
        ac_code = {4'd0, zero_run[3:0]} * 8'd10 + {4'd0, category};

        coefficient_ready = 0;
        chunk_valid = 0;
        chunk_bits = 0;
        chunk_count = 0;
        if (state == BLOCK && coefficient_valid) begin
            if (coefficient_index == 0) begin
                chunk_valid = 1;
                chunk_bits = (20'(category) << category) | {7'd0, amplitude};
                chunk_count = 5'd4 + {1'b0, category};
                coefficient_ready = chunk_ready;
            end else if (coefficient == 0) begin
                if (coefficient_index == 63) begin
                    // The default zero bits are the EOB code.
                    chunk_valid = 1;
                    chunk_count = 8;
                    coefficient_ready = chunk_ready;
                end else
                    coefficient_ready = 1;
            end else if (zero_run >= 16) begin
                chunk_valid = 1;
                chunk_bits = 20'd161;
                chunk_count = 8;
            end else begin
                chunk_valid = 1;
                chunk_bits = (20'(ac_code) << category) | {7'd0, amplitude};
                chunk_count = 5'd8 + {1'b0, category};
                coefficient_ready = chunk_ready;
            end
        end
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
            frame_error <= 0;
        end else begin
            frame_error <= 0;
            case (state)
                IDLE: if (frame_valid) begin
                    if (width == 0 || height == 0)
                        frame_error <= 1;
                    else begin
                        frame_width <= width;
                        frame_height <= height;
                        frame_quant_shift <= quant_shift;
                        last_x <= 13'((width - 16'd1) >> 3);
                        last_y <= 13'((height - 16'd1) >> 3);
                        block_x <= 0;
                        block_y <= 0;
                        previous_dc <= 0;
                        zero_run <= 0;
                        header_index <= 0;
                        ac_table_run <= 0;
                        ac_table_size <= 1;
                        state <= HEADER;
                    end
                end
                HEADER: if (byte_ready) begin
                    header_index <= header_index + 9'd1;
                    if (header_index >= 135 && header_index <= 294) begin
                        if (ac_table_size == 10) begin
                            ac_table_run <= ac_table_run + 4'd1;
                            ac_table_size <= 1;
                        end else
                            ac_table_size <= ac_table_size + 4'd1;
                    end
                    if (header_index == 305)
                        state <= BLOCK;
                end
                BLOCK: if (coefficient_valid) begin
                    if (coefficient_ready) begin
                        if (coefficient_index == 0) begin
                            previous_dc <= coefficient;
                            zero_run <= 0;
                        end else if (coefficient == 0)
                            zero_run <= zero_run + 6'd1;
                        else
                            zero_run <= 0;
                        if (coefficient_index == 63) begin
                            if (block_x != last_x)
                                block_x <= block_x + 13'd1;
                            else if (block_y != last_y) begin
                                block_x <= 0;
                                block_y <= block_y + 13'd1;
                            end else
                                state <= FLUSH;
                        end
                    end else if (chunk_valid && chunk_ready)
                        zero_run <= zero_run - 6'd16;
                end
                FLUSH: if (flush_ready)
                    state <= DRAIN;
                DRAIN: if (flushed) begin
                    emit_eoi_second <= 0;
                    state <= EOI;
                end
                EOI: if (byte_ready) begin
                    emit_eoi_second <= 1;
                    if (emit_eoi_second)
                        state <= IDLE;
                end
                default: state <= IDLE;
            endcase
        end
    end
endmodule
