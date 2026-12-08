// Coefficient base and base-range contexts for square DCT_DCT blocks.
module av1_coeff_context #(
    parameter int SIZE = 32
) (
    input  logic [4:0] x, y,
    input  logic [9:0] scan_index,
    input  logic at_eob,
    input  logic [20:0] magnitude,
    input  logic [3:0] right, below, below_right, right_two, below_two,
    output logic [4:0] base_context, range_context,
    output logic [1:0] base_symbol,
    output logic range_present,
    output logic [3:0] range_residual,
    output logic golomb_present,
    output logic [20:0] golomb_value
);
    localparam logic [4:0] EDGE = 5'(SIZE - 1);
    logic [3:0] n_right, n_below, n_below_right, n_right_two, n_below_two;
    logic [5:0] diagonal, base_stat, range_stat;
    logic [4:0] base_offset, range_offset;
    logic [1:0] clipped_magnitude;

    function automatic logic [5:0] clip3(input logic [3:0] value);
        return value > 4'd3 ? 6'd3 : {2'b0, value};
    endfunction

    assign n_right = x < EDGE ? right : 4'd0;
    assign n_below = y < EDGE ? below : 4'd0;
    assign n_below_right = x < EDGE && y < EDGE ? below_right : 4'd0;
    assign n_right_two = x < EDGE - 5'd1 ? right_two : 4'd0;
    assign n_below_two = y < EDGE - 5'd1 ? below_two : 4'd0;
    assign diagonal = {1'b0, x} + {1'b0, y};
    assign base_offset = diagonal < 2 ? 5'd1 : diagonal < 4 ? 5'd6 : 5'd21;
    assign range_offset = diagonal == 0 ? 5'd0 : (x | y) < 2 ? 5'd7 : 5'd14;
    assign base_stat = (clip3(n_right) + clip3(n_below) + clip3(n_below_right) +
                        clip3(n_right_two) + clip3(n_below_two) + 6'd1) >> 1;
    assign range_stat = ({2'b0, n_right} + {2'b0, n_below} + {2'b0, n_below_right} + 6'd1) >> 1;

    always_comb begin
        if (at_eob) begin
            if (scan_index == 0) base_context = 5'd0;
            else if (scan_index <= 10'(SIZE*SIZE/8)) base_context = 5'd1;
            else if (scan_index <= 10'(SIZE*SIZE/4)) base_context = 5'd2;
            else base_context = 5'd3;
        end else if (diagonal == 0) begin
            base_context = 5'd0;
        end else begin
            base_context = base_offset + ((base_stat > 4) ? 5'd4 : 5'(base_stat));
        end
    end

    assign range_context = range_offset + ((range_stat > 6) ? 5'd6 : 5'(range_stat));
    assign clipped_magnitude = magnitude >= 21'd3 ? 2'd3 : magnitude[1:0];
    assign base_symbol = at_eob ? clipped_magnitude - 2'd1 : clipped_magnitude;
    assign range_present = magnitude > 21'd2;
    assign range_residual = !range_present ? 4'd0 : magnitude >= 21'd15 ? 4'd12 : 4'(magnitude - 21'd3);
    assign golomb_present = magnitude > 21'd14;
    assign golomb_value = golomb_present ? magnitude - 21'd15 : 21'd0;
endmodule
