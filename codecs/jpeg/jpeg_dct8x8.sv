// Separable 8x8 DCT. Orthogonal basis in Q10, nearest rounding on both passes.
// Samples are centered at 128. Output is quantized by 2^quant_shift.
module jpeg_dct8x8 #(
    parameter int MAC_LANES = 1
) (
    input  logic               clk, rst,
    input  logic [2:0]         quant_shift,
    input  logic               sample_valid,
    output logic               sample_ready,
    input  logic [7:0]         sample,
    output logic               coefficient_valid,
    input  logic               coefficient_ready,
    output logic signed [11:0] coefficient,
    output logic [5:0]         coefficient_index
);
    typedef enum logic [1:0] {LOAD, ROW, COL, EMIT} state_t;
    state_t state;
    logic signed [8:0] pixels [0:63];
    logic signed [11:0] horizontal [0:63];
    logic signed [11:0] transform [0:63];
    logic [5:0] fill, scan_index;
    logic [2:0] outer, inner, tap, shift_q;
    logic signed [23:0] accumulator, total;
    logic signed [23:0] rounded;
    logic signed [11:0] clipped;
    localparam logic [2:0] LAST_TAP = 3'(8 - MAC_LANES);

    // Round 1024 * (C(u) / 2) * cos((2*x+1)*u*pi/16).
    function automatic logic signed [10:0] cosine(input logic [5:0] address);
        case (address)
+            6'd0: cosine = 11'sd362;
            6'd1: cosine = 11'sd362;
            6'd2: cosine = 11'sd362;
            6'd3: cosine = 11'sd362;
            6'd4: cosine = 11'sd362;
            6'd5: cosine = 11'sd362;
            6'd6: cosine = 11'sd362;
            6'd7: cosine = 11'sd362;
            6'd8: cosine = 11'sd502;
            6'd9: cosine = 11'sd426;
            6'd10: cosine = 11'sd284;
            6'd11: cosine = 11'sd100;
            6'd12: cosine = -11'sd100;
            6'd13: cosine = -11'sd284;
            6'd14: cosine = -11'sd426;
            6'd15: cosine = -11'sd502;
            6'd16: cosine = 11'sd473;
            6'd17: cosine = 11'sd196;
            6'd18: cosine = -11'sd196;
            6'd19: cosine = -11'sd473;
            6'd20: cosine = -11'sd473;
            6'd21: cosine = -11'sd196;
            6'd22: cosine = 11'sd196;
            6'd23: cosine = 11'sd473;
            6'd24: cosine = 11'sd426;
            6'd25: cosine = -11'sd100;
            6'd26: cosine = -11'sd502;
            6'd27: cosine = -11'sd284;
            6'd28: cosine = 11'sd284;
            6'd29: cosine = 11'sd502;
            6'd30: cosine = 11'sd100;
            6'd31: cosine = -11'sd426;
            6'd32: cosine = 11'sd362;
            6'd33: cosine = -11'sd362;
            6'd34: cosine = -11'sd362;
            6'd35: cosine = 11'sd362;
            6'd36: cosine = 11'sd362;
            6'd37: cosine = -11'sd362;
            6'd38: cosine = -11'sd362;
            6'd39: cosine = 11'sd362;
            6'd40: cosine = 11'sd284;
            6'd41: cosine = -11'sd502;
            6'd42: cosine = 11'sd100;
            6'd43: cosine = 11'sd426;
            6'd44: cosine = -11'sd426;
            6'd45: cosine = -11'sd100;
            6'd46: cosine = 11'sd502;
            6'd47: cosine = -11'sd284;
            6'd48: cosine = 11'sd196;
            6'd49: cosine = -11'sd473;
            6'd50: cosine = 11'sd473;
            6'd51: cosine = -11'sd196;
            6'd52: cosine = -11'sd196;
            6'd53: cosine = 11'sd473;
            6'd54: cosine = -11'sd473;
            6'd55: cosine = 11'sd196;
            6'd56: cosine = 11'sd100;
            6'd57: cosine = -11'sd284;
            6'd58: cosine = 11'sd426;
            6'd59: cosine = -11'sd502;
            6'd60: cosine = 11'sd502;
            6'd61: cosine = -11'sd426;
            6'd62: cosine = 11'sd284;
            6'd63: cosine = -11'sd100;
        endcase
    endfunction

    function automatic logic [5:0] zigzag(input logic [5:0] address);
        case (address)
+            6'd0: zigzag = 6'd0;
            6'd1: zigzag = 6'd1;
            6'd2: zigzag = 6'd8;
            6'd3: zigzag = 6'd16;
            6'd4: zigzag = 6'd9;
            6'd5: zigzag = 6'd2;
            6'd6: zigzag = 6'd3;
            6'd7: zigzag = 6'd10;
            6'd8: zigzag = 6'd17;
            6'd9: zigzag = 6'd24;
            6'd10: zigzag = 6'd32;
            6'd11: zigzag = 6'd25;
            6'd12: zigzag = 6'd18;
            6'd13: zigzag = 6'd11;
            6'd14: zigzag = 6'd4;
            6'd15: zigzag = 6'd5;
            6'd16: zigzag = 6'd12;
            6'd17: zigzag = 6'd19;
            6'd18: zigzag = 6'd26;
            6'd19: zigzag = 6'd33;
            6'd20: zigzag = 6'd40;
            6'd21: zigzag = 6'd48;
            6'd22: zigzag = 6'd41;
            6'd23: zigzag = 6'd34;
            6'd24: zigzag = 6'd27;
            6'd25: zigzag = 6'd20;
            6'd26: zigzag = 6'd13;
            6'd27: zigzag = 6'd6;
            6'd28: zigzag = 6'd7;
            6'd29: zigzag = 6'd14;
            6'd30: zigzag = 6'd21;
            6'd31: zigzag = 6'd28;
            6'd32: zigzag = 6'd35;
            6'd33: zigzag = 6'd42;
            6'd34: zigzag = 6'd49;
            6'd35: zigzag = 6'd56;
            6'd36: zigzag = 6'd57;
            6'd37: zigzag = 6'd50;
            6'd38: zigzag = 6'd43;
            6'd39: zigzag = 6'd36;
            6'd40: zigzag = 6'd29;
            6'd41: zigzag = 6'd22;
            6'd42: zigzag = 6'd15;
            6'd43: zigzag = 6'd23;
            6'd44: zigzag = 6'd30;
            6'd45: zigzag = 6'd37;
            6'd46: zigzag = 6'd44;
            6'd47: zigzag = 6'd51;
            6'd48: zigzag = 6'd58;
            6'd49: zigzag = 6'd59;
            6'd50: zigzag = 6'd52;
            6'd51: zigzag = 6'd45;
            6'd52: zigzag = 6'd38;
            6'd53: zigzag = 6'd31;
            6'd54: zigzag = 6'd39;
            6'd55: zigzag = 6'd46;
            6'd56: zigzag = 6'd53;
            6'd57: zigzag = 6'd60;
            6'd58: zigzag = 6'd61;
            6'd59: zigzag = 6'd54;
            6'd60: zigzag = 6'd47;
            6'd61: zigzag = 6'd55;
            6'd62: zigzag = 6'd62;
            6'd63: zigzag = 6'd63;
        endcase
    endfunction

    function automatic logic signed [23:0] round_shift(
        input logic signed [23:0] value, input logic [4:0] shift_amt
    );
        logic signed [23:0] absolute_value, rounded_magnitude;
        absolute_value = value < 0 ? -value : value;
        rounded_magnitude = (absolute_value + (24'sd1 <<< (shift_amt - 1))) >>> shift_amt;
        round_shift = value < 0 ? -rounded_magnitude : rounded_magnitude;
    endfunction

    always_comb begin
        total = accumulator;
        for (int lane = 0; lane < MAC_LANES; lane++) begin
            logic [2:0] index;
            logic signed [11:0] value;
            logic signed [10:0] weight;
            index = tap + 3'(lane);
            value = state == ROW ? 12'(pixels[{outer, index}]) : horizontal[{index, inner}];
            weight = cosine({state == ROW ? inner : outer, index});
            total = total + value * weight;
        end
        rounded = round_shift(total, state == ROW ? 5'd10 : 5'd10 + {2'd0, shift_q});
        clipped = 12'(rounded);
        if (state == COL) begin
            if (rounded > 1023)
                clipped = 1023;
            else if (rounded < -1023)
                clipped = (outer == 0 && inner == 0) ? -1024 : -1023;
        end
    end

    assign sample_ready = !rst && state == LOAD;
    assign coefficient_valid = !rst && state == EMIT;
    assign coefficient = transform[zigzag(scan_index)];
    assign coefficient_index = scan_index;

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= LOAD;
            fill <= 0;
        end else begin
            case (state)
                LOAD: if (sample_valid) begin
                    pixels[fill] <= $signed({1'b0, sample}) - 9'sd128;
                    fill <= fill + 6'd1;
                    if (fill == 0)
                        shift_q <= quant_shift;
                    if (fill == 63) begin
                        outer <= 0;
                        inner <= 0;
                        tap <= 0;
                        accumulator <= 0;
                        state <= ROW;
                    end
                end
                ROW, COL: begin
                    if (tap == LAST_TAP) begin
                        tap <= 0;
                        accumulator <= 0;
                        if (state == ROW)
                            horizontal[{outer, inner}] <= 12'(rounded);
                        else
                            transform[{outer, inner}] <= clipped;
                        inner <= inner + 3'd1;
                        if (inner == 7) begin
                            outer <= outer + 3'd1;
                            if (outer == 7) begin
                                state <= state == ROW ? COL : EMIT;
                                scan_index <= 0;
                            end
                        end
                    end else begin
                        tap <= tap + 3'(MAC_LANES);
                        accumulator <= total;
                    end
                end
                EMIT: if (coefficient_ready) begin
                    scan_index <= scan_index + 6'd1;
                    if (scan_index == 63)
                        state <= LOAD;
                end
                default: state <= LOAD;
            endcase
        end
    end
endmodule
