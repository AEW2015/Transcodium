`timescale 1ns/1ps
// HEVC arithmetic decode process (ITU-T H.265 section 9.3.4).
// Context state belongs to the syntax controller. Supply 0=decision,
// 1=bypass, 2=termination, and take the updated context with the response.
module hevc_cabac (
    input  logic clk, reset, start,
    input  logic bit_valid, bit_data,
    output logic bit_ready,
    input  logic cmd_valid,
    output logic cmd_ready,
    input  logic [1:0] cmd_mode,
    input  logic [5:0] cmd_probability,
    input  logic cmd_mps,
    output logic bin_valid,
    input  logic bin_ready,
    output logic bin_data,
    output logic [5:0] bin_probability,
    output logic bin_mps,
    output logic error
);
    localparam logic [31:0] LPS [0:63] = '{
        32'h80b0d0f0,32'h80a7c5e3,32'h809ebbd8,32'h7b96b2cd,
        32'h748ea9c3,32'h6f87a0b9,32'h698098af,32'h647a90a6,
        32'h5f74899e,32'h5a6e8296,32'h55687b8e,32'h51637587,
        32'h4d5e6f80,32'h4959697a,32'h45556474,32'h42505f6e,
        32'h3e4c5a68,32'h3b485663,32'h3845515e,32'h35414d59,
        32'h333e4955,32'h303b4550,32'h2e38424c,32'h2b353f48,
        32'h29323b45,32'h27303841,32'h252d363e,32'h232b333b,
        32'h21293038,32'h20272e35,32'h1e252b32,32'h1d232930,
        32'h1b21272d,32'h1a1f252b,32'h181e2329,32'h171c2127,
        32'h161b2025,32'h151a1e23,32'h14181d21,32'h13171b1f,
        32'h12161a1e,32'h1115191c,32'h1014171b,32'h0f131619,
        32'h0e121518,32'h0e111417,32'h0d101316,32'h0c0f1215,
        32'h0c0e1114,32'h0b0e1013,32'h0b0d0f12,32'h0a0c0f11,
        32'h0a0c0e10,32'h090b0d0f,32'h090b0c0e,32'h080a0c0e,
        32'h08090b0d,32'h07090b0c,32'h07090a0c,32'h07080a0b,
        32'h0608090b,32'h0607090a,32'h06070809,32'h02020202
    };
    localparam logic [5:0] NEXT_LPS [0:63] = '{
        6'd0,6'd0,6'd1,6'd2,6'd2,6'd4,6'd4,6'd5,6'd6,6'd7,6'd8,6'd9,6'd9,6'd11,6'd11,6'd12,
        6'd13,6'd13,6'd15,6'd15,6'd16,6'd16,6'd18,6'd18,6'd19,6'd19,6'd21,6'd21,6'd22,6'd22,6'd23,6'd24,
        6'd24,6'd25,6'd26,6'd26,6'd27,6'd27,6'd28,6'd29,6'd29,6'd30,6'd30,6'd30,6'd31,6'd32,6'd32,6'd33,
        6'd33,6'd33,6'd34,6'd34,6'd35,6'd35,6'd35,6'd36,6'd36,6'd36,6'd37,6'd37,6'd37,6'd38,6'd38,6'd63
    };

    typedef enum logic [2:0] {STOPPED, INIT, DECODE, SHIFT, RESPONSE} state_t;
    state_t state;
    logic [3:0] initial_count;
    logic [8:0] range, offset;
    logic [8:0] low_range, range_lps;
    logic [8:0] decision_range;
    (* syn_romstyle = "logic" *) logic [31:0] lps_row;
    (* syn_romstyle = "logic" *) wire [5:0] next_lps = NEXT_LPS[cmd_probability];
    logic [9:0] bypass_offset;
    logic is_lps, terminated;

    always_comb begin
        lps_row = LPS[cmd_probability];
        case (range[7:6])
            0: range_lps = {1'b0, lps_row[31:24]};
            1: range_lps = {1'b0, lps_row[23:16]};
            2: range_lps = {1'b0, lps_row[15:8]};
            default: range_lps = {1'b0, lps_row[7:0]};
        endcase
        low_range = range - range_lps;
        is_lps = offset >= low_range;
        decision_range = is_lps ? range_lps : low_range;
        bypass_offset = {offset, bit_data};
        cmd_ready = !reset && !start && state == DECODE && (cmd_mode != 1 || bit_valid);
        bit_ready = !reset && !start && (state == INIT || state == SHIFT ||
                                    (state == DECODE && cmd_valid && cmd_mode == 1));
        bin_valid = !reset && state == RESPONSE;
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= STOPPED;
            error <= 0;
        end else if (start) begin
            offset <= 0;
            range <= 510;
            initial_count <= 0;
            terminated <= 0;
            error <= 0;
            state <= INIT;
        end else begin
            case (state)
                INIT: if (bit_valid) begin
                    offset <= {offset[7:0], bit_data};
                    initial_count <= initial_count + 1'b1;
                    if (initial_count == 8) begin
                        if ({offset[7:0], bit_data} >= 9'd510) begin
                            error <= 1;
                            state <= STOPPED;
                        end else
                            state <= DECODE;
                    end
                end
                DECODE: if (cmd_valid && cmd_ready) begin
                    bin_probability <= cmd_probability;
                    bin_mps <= cmd_mps;
                    case (cmd_mode)
                        0: begin
                            bin_data <= cmd_mps ^ is_lps;
                            if (is_lps) begin
                                offset <= offset - low_range;
                                bin_probability <= next_lps;
                                if (cmd_probability == 0) bin_mps <= !cmd_mps;
                            end else if (cmd_probability < 62)
                                bin_probability <= cmd_probability + 1'b1;
                            range <= decision_range;
                            state <= decision_range[8] ? RESPONSE : SHIFT;
                        end
                        1: begin
                            bin_data <= bypass_offset >= {1'b0, range};
                            offset <= bypass_offset >= {1'b0, range} ?
                                      9'(bypass_offset - {1'b0, range}) : bypass_offset[8:0];
                            state <= RESPONSE;
                        end
                        2: begin
                            range <= range - 9'd2;
                            bin_data <= offset >= range - 9'd2;
                            terminated <= offset >= range - 9'd2;
                            state <= offset >= range - 9'd2 || range >= 258 ? RESPONSE : SHIFT;
                        end
                        default: begin
                            error <= 1;
                            state <= STOPPED;
                        end
                    endcase
                end
                SHIFT: if (bit_valid) begin
                    offset <= {offset[7:0], bit_data};
                    range <= {range[7:0], 1'b0};
                    if (range[7]) state <= RESPONSE;
                end
                RESPONSE: if (bin_ready) state <= terminated ? STOPPED : DECODE;
                default: ;
            endcase
        end
    end
endmodule
