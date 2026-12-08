// Square 8-bit AV1 transform core with four row-major input and output lanes.
module av1_dct_square_core #(
    parameter int SIZE = 32,
    parameter bit INVERSE = 1'b0
) (
    input  logic        clk, rst,
    input  logic        in_valid,
    output logic        in_ready,
    input  logic signed [20:0] in_data [0:3],
    output logic        out_valid,
    input  logic        out_ready,
    output logic [4:0]  out_y, out_x,
    output logic signed [19:0] out_data [0:3],
    output logic        out_last
);
    localparam int ADDRESS_BITS = $clog2(SIZE);
    typedef logic [ADDRESS_BITS-1:0] address_t;
    typedef logic signed [19:0] value_t;
    localparam address_t LAST_LINE = address_t'(SIZE - 1);
    localparam address_t LAST_GROUP = address_t'(SIZE - 4);
    localparam int COLUMN_SHIFT = SIZE == 32 ? 4 : 2;
    localparam value_t COLUMN_ROUND = value_t'(1 << (COLUMN_SHIFT - 1));
    typedef enum logic [2:0] {CAPTURE, READ_VECTOR, START_VECTOR, WRITE_VECTOR, READ_OUTPUT, SEND_OUTPUT} phase_t;

    phase_t phase;
    address_t line, group;
    logic is_column, line_ready, line_valid;
    value_t captured [0:3];
    value_t bank_read [0:SIZE-1], line_input [0:SIZE-1], line_output [0:SIZE-1];

    assign in_ready = !rst && phase == CAPTURE;
    assign out_valid = !rst && phase == SEND_OUTPUT;
    assign out_y = 5'(line);
    assign out_x = 5'(group);
    assign out_last = out_valid && line == LAST_LINE && group == LAST_GROUP;

    function automatic value_t clip_input(input logic signed [20:0] data);
        if (INVERSE && data < -21'sd32768) return -20'sd32768;
        if (INVERSE && data > 21'sd32767) return 20'sd32767;
        return value_t'(data);
    endfunction

    function automatic value_t scale_vector(input value_t data, input logic column);
        if (INVERSE) return column ? (data + 20'sd8) >>> 4 : (data + 20'sd2) >>> 2;
        return column ? (data + COLUMN_ROUND) >>> COLUMN_SHIFT : data;
    endfunction

    for (genvar lane = 0; lane < 4; ++lane) begin : interface_lanes
        assign captured[lane] = clip_input(in_data[lane]);
        assign out_data[lane] = bank_read[address_t'(line + group + address_t'(lane))];
    end

    // Bank = (row + column) mod SIZE, address = column. Every complete row
    // and every column touches all banks exactly once. Both passes overwrite
    // their completed vectors in place without disturbing later vectors.
    for (genvar bank = 0; bank < SIZE; ++bank) begin : memories
        localparam address_t BANK = address_t'(bank);
        value_t storage [0:SIZE-1];
        address_t vector_address, vector_lane, capture_lane;

        assign vector_lane = BANK - line;
        assign vector_address = is_column ? line : vector_lane;
        assign capture_lane = vector_lane - group;
        assign line_input[bank] = !INVERSE && is_column ? bank_read[address_t'(BANK + line)] <<< 2 :
                                                         bank_read[address_t'(BANK + line)];

        always_ff @(posedge clk) begin
            if (phase == READ_VECTOR || phase == READ_OUTPUT) bank_read[bank] <= storage[vector_address];
            if (in_ready && in_valid && capture_lane < address_t'(4)) begin
                storage[address_t'(group + capture_lane)] <= captured[capture_lane[1:0]];
            end else if (phase == WRITE_VECTOR && line_valid) begin
                storage[vector_address] <= scale_vector(line_output[vector_lane], is_column);
            end
        end
    end

    av1_dct_line #(.SIZE(SIZE), .INVERSE(INVERSE)) butterfly (
        .clk, .rst, .in_valid(phase == START_VECTOR), .in_ready(line_ready),
        .in_cos13(!INVERSE && SIZE == 16 && is_column), .in_samples(line_input),
        .out_valid(line_valid), .out_ready(phase == WRITE_VECTOR), .out_coeff(line_output)
    );

    always_ff @(posedge clk) begin
        if (rst) begin
            phase <= CAPTURE;
            line <= '0;
            group <= '0;
            is_column <= 1'b0;
        end else case (phase)
            CAPTURE: if (in_valid) begin
                if (group == LAST_GROUP) begin
                    group <= '0;
                    line <= line + address_t'(1);
                    if (line == LAST_LINE) begin
                        is_column <= !INVERSE;
                        phase <= READ_VECTOR;
                    end
                end else begin
                    group <= group + address_t'(4);
                end
            end
            READ_VECTOR: phase <= START_VECTOR;
            START_VECTOR: if (line_ready) phase <= WRITE_VECTOR;
            WRITE_VECTOR: if (line_valid) begin
                line <= line + address_t'(1);
                if (line == LAST_LINE && is_column == INVERSE) begin
                    is_column <= 1'b0;
                    phase <= READ_OUTPUT;
                end else begin
                    if (line == LAST_LINE) is_column <= !is_column;
                    phase <= READ_VECTOR;
                end
            end
            READ_OUTPUT: phase <= SEND_OUTPUT;
            SEND_OUTPUT: if (out_ready) begin
                if (group == LAST_GROUP) begin
                    group <= '0;
                    line <= line + address_t'(1);
                    if (line == LAST_LINE) phase <= CAPTURE;
                    else phase <= READ_OUTPUT;
                end else begin
                    group <= group + address_t'(4);
                end
            end
            default: phase <= CAPTURE;
        endcase
    end

    if (SIZE != 16 && SIZE != 32) begin : invalid_size
        initial $fatal(1, "AV1 DCT supports square 16- and 32-point transforms");
    end
endmodule
