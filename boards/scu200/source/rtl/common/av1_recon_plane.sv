`timescale 1ns/1ps

// Diagonal bank mapping gives one read and one write per bank for either axis.
module transpose_bank #(
    parameter int N = 16, W = 18, AW = $clog2(N)
)(
    input logic clk, write_en, read_en, read_column,
    input logic [AW-1:0] write_index, read_index,
    input logic signed [W-1:0] write_vector [0:N-1],
    output logic signed [W-1:0] read_vector [0:N-1]
);
    logic [AW-1:0] read_index_q;
    logic signed [W-1:0] bank_result [0:N-1];
    always_ff @(posedge clk)
        if (read_en) read_index_q <= read_index;

    for (genvar bank = 0; bank < N; bank++) begin : banks
        (* ram_style = "distributed" *) logic signed [W-1:0] rows [0:N-1];
        wire [AW-1:0] write_lane = AW'(bank) - write_index;
        wire [AW-1:0] read_row = read_column ? AW'(bank) - read_index : read_index;
        wire [AW-1:0] read_bank = AW'(bank) + read_index_q;
        always_ff @(posedge clk) begin
            if (write_en) rows[write_index] <= write_vector[write_lane];
            if (read_en) bank_result[bank] <= rows[read_row];
        end
        assign read_vector[bank] = bank_result[read_bank];
    end
endmodule

module quant_lane (
    input logic clk, dc,
    input logic signed [17:0] coefficient,
    input logic [14:0] round_dc, round_ac, quant_dc, quant_ac, dequant_dc, dequant_ac,
    output logic signed [17:0] level,
    output logic signed [17:0] dequantized
);
    wire [17:0] magnitude = coefficient[17] ? 18'(-coefficient) : 18'(coefficient);
    wire [18:0] rounded = {1'b0, magnitude} + {4'b0, dc ? round_dc : round_ac};
    wire [14:0] step = dc ? dequant_dc : dequant_ac;
    logic [14:0] bounded, quant_q, step_q, step_qq;
    logic sign_q, sign_qq;
    (* use_dsp = "yes" *) logic [29:0] product;
    (* use_dsp = "yes" *) logic [28:0] inverse_product;
    logic [13:0] level_mag;
    logic sign_qqq;

    always_ff @(posedge clk) begin
        bounded <= ({magnitude, 1'b0} < {4'b0, step}) ? 15'd0 :
                   (rounded > 32767 ? 15'd32767 : rounded[14:0]);
        quant_q <= dc ? quant_dc : quant_ac;
        step_q <= step;
        sign_q <= coefficient[17];
        product <= bounded * quant_q;
        step_qq <= step_q;
        sign_qq <= sign_q;
        inverse_product <= product[29:16] * step_qq;
        level_mag <= product[29:16];
        sign_qqq <= sign_qq;
    end
    assign level = sign_qqq ? -$signed({4'b0, level_mag}) : $signed({4'b0, level_mag});
    assign dequantized = sign_qqq ? -$signed(inverse_product[17:0]) :
                                     $signed(inverse_product[17:0]);
endmodule

module recon_plane #(
    parameter int N = 16, AW = $clog2(N)
)(
    input logic clk, reset,
    input logic in_valid,
    output logic in_ready,
    input logic [8*N-1:0] source_row, prediction_row,
    // Factors are held until the block drains. Values follow libaom fast quant.
    input logic [14:0] round_dc, round_ac, quant_dc, quant_ac, dequant_dc, dequant_ac,
    output logic q_valid,
    output logic [AW-1:0] q_row,
    output logic [18*N-1:0] q_levels,
    output logic out_valid,
    output logic [AW-1:0] out_column,
    output logic [8*N-1:0] reconstructed_column
);
    typedef enum logic [2:0] { LOAD, FWD_COL, FWD_ROW, INV_ROW, INV_COL, DRAIN } phase_t;
    phase_t phase;
    logic [AW:0] issued;
    logic [AW-1:0] received;
    logic read_valid, fwd_first, recon_pending;
    logic [2:0] q_pipe;
    logic [AW-1:0] output_index;

    logic a_write, a_read, a_col, b_write, b_read, p_read;
    logic [AW-1:0] a_write_idx, a_read_idx, b_read_idx;
    logic signed [17:0] a_write_data [0:N-1], a_read_data [0:N-1];
    logic signed [17:0] b_write_data [0:N-1], b_read_data [0:N-1];
    logic signed [7:0] p_write_data [0:N-1], p_read_data [0:N-1];
    logic signed [17:0] fwd_in [0:N-1], fwd_out [0:N-1];
    logic signed [17:0] inv_in [0:N-1], inv_out [0:N-1], inv_col_q [0:N-1];
    logic signed [17:0] q_level [0:N-1], dequant [0:N-1];
    logic fwd_valid, inv_valid;

    function automatic logic signed [17:0] shift_round(
        input logic signed [17:0] x, input int shift
    );
        return 18'((19'(x) + (19'sd1 <<< (shift - 1))) >>> shift);
    endfunction

    function automatic logic signed [17:0] clip_coeff(input logic signed [17:0] x);
        if (x > 32767) return 18'sd32767;
        if (x < -32768) return -18'sd32768;
        return x;
    endfunction

    function automatic logic [7:0] clip_pixel(input logic signed [18:0] x);
        if (x < 0) return 0;
        if (x > 255) return 255;
        return x[7:0];
    endfunction

    assign in_ready = phase == LOAD;
    wire load_row = in_valid && in_ready;
    assign a_write = load_row || (phase == FWD_ROW && q_pipe[2]);
    assign a_write_idx = received;
    assign a_read = (phase == FWD_COL || phase == INV_ROW) && issued < N;
    assign a_col = phase == FWD_COL;
    assign a_read_idx = issued[AW-1:0];
    assign b_write = (phase == FWD_COL && fwd_valid) || (phase == INV_ROW && inv_valid);
    assign b_read = (phase == FWD_ROW || phase == INV_COL) && issued < N;
    assign b_read_idx = issued[AW-1:0];
    assign p_read = phase == INV_COL && inv_valid;
    assign q_valid = phase == FWD_ROW && q_pipe[2];
    assign q_row = received;

    transpose_bank #(.N(N)) bank_a(
        clk, a_write, a_read, a_col, a_write_idx, a_read_idx, a_write_data, a_read_data
    );
    transpose_bank #(.N(N)) bank_b(
        clk, b_write, b_read, 1'b1, received, b_read_idx, b_write_data, b_read_data
    );
    transpose_bank #(.N(N), .W(8)) predictor(
        clk, load_row, p_read, 1'b1, received, received, p_write_data, p_read_data
    );

    if (N == 16) begin : luma
        av1_fdct16_pipe fwd(clk, reset, read_valid && (phase == FWD_COL || phase == FWD_ROW),
                            phase == FWD_ROW, fwd_in, fwd_valid, fwd_out);
        av1_idct16_pipe inv(clk, reset, read_valid && (phase == INV_ROW || phase == INV_COL),
                            1'b1, inv_in, inv_valid, inv_out);
    end else begin : chroma
        av1_fdct8_pipe fwd(clk, reset, read_valid && (phase == FWD_COL || phase == FWD_ROW),
                           1'b0, fwd_in, fwd_valid, fwd_out);
        av1_idct8_pipe inv(clk, reset, read_valid && (phase == INV_ROW || phase == INV_COL),
                           1'b1, inv_in, inv_valid, inv_out);
    end

    for (genvar lane = 0; lane < N; lane++) begin : vector_lanes
        wire [7:0] source = source_row[8*lane+:8];
        wire [7:0] pred = prediction_row[8*lane+:8];
        assign p_write_data[lane] = pred;
        assign a_write_data[lane] = phase == LOAD ?
            $signed({10'b0, source}) - $signed({10'b0, pred}) : dequant[lane];
        assign b_write_data[lane] = shift_round(
            phase == FWD_COL ? fwd_out[lane] : inv_out[lane], N == 16 ? 2 : 1);
        assign fwd_in[lane] = phase == FWD_COL ? a_read_data[lane] <<< 2 : b_read_data[lane];
        assign inv_in[lane] = clip_coeff(phase == INV_ROW ? a_read_data[lane] : b_read_data[lane]);
        quant_lane quantize(clk, fwd_first && lane == 0, fwd_out[lane],
            round_dc, round_ac, quant_dc, quant_ac, dequant_dc, dequant_ac,
            q_level[lane], dequant[lane]);
        assign q_levels[lane*18+:18] = q_level[lane];
        always_ff @(posedge clk) begin
            if (p_read) inv_col_q[lane] <= shift_round(inv_out[lane], 4);
            if (recon_pending)
                reconstructed_column[lane*8+:8] <= clip_pixel(
                    19'(inv_col_q[lane]) + $signed({11'b0, p_read_data[lane]}));
        end
    end

    wire phase_result = load_row || b_write || q_valid || p_read;
    always_ff @(posedge clk) begin
        if (reset) begin
            phase <= LOAD;
            issued <= 0;
            received <= 0;
            read_valid <= 0;
            q_pipe <= 0;
            fwd_first <= 1;
            recon_pending <= 0;
            out_valid <= 0;
        end else begin
            read_valid <= a_read || b_read;
            q_pipe <= {q_pipe[1:0], phase == FWD_ROW && fwd_valid};
            if (phase == FWD_ROW && fwd_valid) fwd_first <= 0;
            if (a_read || b_read) issued <= issued + 1'b1;
            recon_pending <= p_read;
            out_valid <= recon_pending;
            if (p_read) output_index <= received;
            if (recon_pending) out_column <= output_index;
            if (phase_result) begin
                received <= received + 1'b1;
                if (&received) begin
                    issued <= 0;
                    case (phase)
                        LOAD: phase <= FWD_COL;
                        FWD_COL: begin phase <= FWD_ROW; fwd_first <= 1; end
                        FWD_ROW: phase <= INV_ROW;
                        INV_ROW: phase <= INV_COL;
                        INV_COL: phase <= DRAIN;
                        default: phase <= LOAD;
                    endcase
                end
            end
            if (phase == DRAIN) phase <= LOAD;
        end
    end
endmodule
