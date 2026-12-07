// Streaming PNG with bounded IDAT buffering and a single zlib stream per image.
module png_stream_encoder #(
    parameter int CHANNELS = 3,
    parameter int CHUNK_BYTES = 1024,
    parameter int RUN_MATCH = 1
) (
    input  logic        clk, rst,
    input  logic        start_valid,
    output logic        start_ready,
    input  logic [15:0] width, height,
    input  logic        sub_filter,
    input  logic        pixel_valid,
    output logic        pixel_ready,
    input  logic [7:0]  pixel_data,
    output logic        out_valid,
    input  logic        out_ready,
    output logic [7:0]  out_data,
    output logic        out_last
);
    localparam int CHUNK_INDEX_BITS = $clog2(CHUNK_BYTES);
    localparam int CHUNK_COUNT_BITS = $clog2(CHUNK_BYTES + 1);
    localparam logic [7:0] COLOR_TYPE = CHANNELS == 1 ? 8'd0 : CHANNELS == 3 ? 8'd2 : 8'd6;
    typedef enum logic [3:0] {IDLE, SIGNATURE, IHDR, IHDR_CRC, COLLECT,
                              IDAT, PAYLOAD, IDAT_CRC, IEND} state_t;
    state_t state;
    logic [7:0] bank [0:CHUNK_BYTES-1];
    logic [CHUNK_COUNT_BITS-1:0] length;
    logic [CHUNK_INDEX_BITS-1:0] address;
    logic [31:0] chunk_length;
    logic [4:0] index;
    logic [15:0] columns, rows, row;
    logic [17:0] row_bytes, column_byte;
    logic filter, row_header, input_done, final_chunk, valid_size;
    logic [7:0] left_samples [0:CHANNELS-1];
    logic comp_start_ready, comp_in_valid, comp_in_ready, comp_in_last;
    logic comp_valid, comp_ready, comp_last;
    logic [7:0] comp_in_data, comp_data;
    logic [31:0] crc, final_crc;

    function automatic logic [31:0] crc_update(input logic [31:0] current, input logic [7:0] data);
        logic [31:0] value;
        value = current ^ {24'b0, data};
        for (int bit_index = 0; bit_index < 8; bit_index++) begin
            value = (value >> 1) ^ (value[0] ? 32'hedb88320 : 32'b0);
        end
        crc_update = value;
    endfunction

    function automatic logic [7:0] network_byte(input logic [31:0] value, input logic [1:0] number);
        network_byte = value[8 * (3 - int'(number)) +: 8];
    endfunction

    assign valid_size = width != 0 && height != 0;
    assign start_ready = state == IDLE && comp_start_ready && valid_size;
    assign comp_ready = state == COLLECT;
    assign pixel_ready = state != IDLE && !input_done && !row_header && comp_in_ready;
    assign comp_in_valid = state != IDLE && !input_done && (row_header || pixel_valid);
    assign comp_in_data = row_header ? {7'b0, filter} :
                          filter ? pixel_data - left_samples[CHANNELS-1] : pixel_data;
    assign comp_in_last = !row_header && column_byte == row_bytes - 1'b1 && row == rows - 1'b1;

    deflate_fixed_zlib #(.RUN_MATCH(RUN_MATCH)) compressor (
        .clk, .rst, .start_valid(start_valid && start_ready), .start_ready(comp_start_ready),
        .source_valid(comp_in_valid), .source_ready(comp_in_ready), .source_data(comp_in_data),
        .source_last(comp_in_last), .out_valid(comp_valid), .out_ready(comp_ready),
        .out_data(comp_data), .out_last(comp_last)
    );

    always_comb begin
        out_valid = state != IDLE && state != COLLECT;
        out_data = '0;
        out_last = state == IEND && index == 11;
        chunk_length = 32'(length);
        final_crc = ~crc;
        case (state)
            SIGNATURE: out_data = 8'(64'h89504e470d0a1a0a >> (8 * (7 - int'(index))));
            IHDR: begin
                case (index)
                    3: out_data = 8'd13;
                    4: out_data = "I";
                    5: out_data = "H";
                    6: out_data = "D";
                    7: out_data = "R";
                    10: out_data = columns[15:8];
                    11: out_data = columns[7:0];
                    14: out_data = rows[15:8];
                    15: out_data = rows[7:0];
                    16: out_data = 8'd8;
                    17: out_data = COLOR_TYPE;
                    default: out_data = 0;
                endcase
            end
            IHDR_CRC, IDAT_CRC: out_data = network_byte(final_crc, index[1:0]);
            IDAT: begin
                case (index)
                    4: out_data = "I";
                    5: out_data = "D";
                    6: out_data = "A";
                    7: out_data = "T";
                    default: out_data = network_byte(chunk_length, index[1:0]);
                endcase
            end
            PAYLOAD: out_data = bank[address];
            IEND: out_data = 8'(96'h0000000049454e44ae426082 >> (8 * (11 - int'(index))));
            default: begin end
        endcase
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
            length <= 0;
            address <= 0;
            index <= 0;
            crc <= '1;
            columns <= 0;
            rows <= 0;
            row <= 0;
            row_bytes <= 0;
            column_byte <= 0;
            filter <= 0;
            row_header <= 0;
            input_done <= 1;
            final_chunk <= 0;
            for (int channel = 0; channel < CHANNELS; channel++) left_samples[channel] <= 0;
        end else begin
            if (comp_in_valid && comp_in_ready) begin
                if (row_header) begin
                    row_header <= 0;
                    for (int channel = 0; channel < CHANNELS; channel++) left_samples[channel] <= 0;
                end else begin
                    left_samples[0] <= pixel_data;
                    for (int channel = 1; channel < CHANNELS; channel++)
                        left_samples[channel] <= left_samples[channel-1];
                    if (comp_in_last) input_done <= 1;
                    if (column_byte == row_bytes - 1'b1) begin
                        column_byte <= 0;
                        row <= row + 1'b1;
                        row_header <= 1;
                    end else begin
                        column_byte <= column_byte + 1'b1;
                    end
                end
            end

            if (start_valid && start_ready) begin
                columns <= width;
                rows <= height;
                row_bytes <= 18'(width) * 18'(CHANNELS);
                column_byte <= 0;
                row <= 0;
                row_header <= 1;
                input_done <= 0;
                filter <= sub_filter;
                state <= SIGNATURE;
                index <= 0;
                crc <= '1;
            end else if (state == COLLECT && comp_valid) begin
                bank[length[CHUNK_INDEX_BITS-1:0]] <= comp_data;
                length <= length + 1'b1;
                if (length == CHUNK_COUNT_BITS'(CHUNK_BYTES - 1) || comp_last) begin
                    final_chunk <= comp_last;
                    index <= 0;
                    crc <= '1;
                    state <= IDAT;
                end
            end else if (out_valid && out_ready) begin
                index <= index + 1'b1;
                case (state)
                    SIGNATURE: if (index == 7) begin state <= IHDR; index <= 0; end
                    IHDR: begin
                        if (index >= 4) crc <= crc_update(crc, out_data);
                        if (index == 20) begin state <= IHDR_CRC; index <= 0; end
                    end
                    IHDR_CRC: if (index == 3) begin state <= COLLECT; length <= 0; end
                    IDAT: begin
                        if (index >= 4) crc <= crc_update(crc, out_data);
                        if (index == 7) begin state <= PAYLOAD; address <= 0; end
                    end
                    PAYLOAD: begin
                        crc <= crc_update(crc, out_data);
                        address <= address + 1'b1;
                        if (CHUNK_COUNT_BITS'(address) == length - 1'b1) begin
                            state <= IDAT_CRC;
                            index <= 0;
                        end
                    end
                    IDAT_CRC: if (index == 3) begin
                        state <= final_chunk ? IEND : COLLECT;
                        length <= 0;
                        index <= 0;
                    end
                    IEND: if (index == 11) state <= IDLE;
                    default: begin end
                endcase
            end
        end
    end
endmodule
