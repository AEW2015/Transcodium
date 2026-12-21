// Constrained Baseline fixed-QP 1080p encoder. Each IDR macroblock uses
// I16x16 luma/chroma DC prediction with zero coded residual when every
// reconstructed sample is within MAX_ERROR. Otherwise it uses I_PCM.
module avc_intra_dc1080 #(
    parameter logic [7:0] MAX_ERROR = 8'd16
) (
    input  logic       clk,
    input  logic       reset,
    input  logic       start_valid,
    output logic       start_ready,
    input  logic       pixel_valid,
    output logic       pixel_ready,
    input  logic [7:0] pixel_data,
    output logic       byte_valid,
    input  logic       byte_ready,
    output logic [7:0] byte_data,
    output logic       byte_last
);
    `include "avc_intra_dc_headers.svh"

    localparam int HeaderIndexBits = $clog2(HeaderBytes);
    typedef enum logic [3:0] {
        IDLE, HEADER, PREDICT, LOAD, WRITE_EDGES, CODE, ALIGN, PCM, RBSP_STOP, RBSP_ALIGN
    } state_t;
    state_t state;

    logic idr_id;
    logic [HeaderIndexBits-1:0] header_index;
    logic [6:0] mb_x, mb_y;
    logic [8:0] sample_index;
    logic [7:0] samples [384];
    logic [127:0] top_y [120], left_y, bottom_y, right_y;
    logic [63:0] top_u [120], top_v [120], left_u, left_v, bottom_u, bottom_v, right_u, right_v;
    logic top_pcm [120], left_pcm;
    logic [7:0] pred_y, pred_u [4], pred_v [4];
    logic [1:0] chroma_tile;
    logic top_available, left_available, is_luma, is_v, use_pcm, n_high;
    logic [7:0] predicted, error;

    logic [12:0] codeword;
    logic [3:0] code_bits;
    logic [6:0] partial;
    logic [2:0] partial_bits;
    logic [1:0] zeros;
    logic [7:0] raw_byte;
    logic bit_source, bit_value, bit_consumed, raw_valid, escaped, raw_consumed;
    logic finish_block, final_block;

    function automatic logic [11:0] sum16(input logic [127:0] edge_bytes);
        logic [11:0] sum;
        sum = 0;
        for (int pixel = 0; pixel < 16; pixel++) sum += {4'b0, edge_bytes[8*pixel +: 8]};
        return sum;
    endfunction

    function automatic logic [9:0] sum4(input logic [31:0] edge_bytes);
        return {2'b0, edge_bytes[7:0]} + {2'b0, edge_bytes[15:8]} +
               {2'b0, edge_bytes[23:16]} + {2'b0, edge_bytes[31:24]};
    endfunction

    function automatic logic [7:0] luma_dc(
        input logic [127:0] top, left,
        input logic have_top, have_left
    );
        logic [12:0] sum_top, sum_left;
        sum_top = {1'b0, sum16(top)};
        sum_left = {1'b0, sum16(left)};
        case ({have_top, have_left})
            2'b11: return 8'((sum_top + sum_left + 13'd16) >> 5);
            2'b10: return 8'((sum_top + 13'd8) >> 4);
            2'b01: return 8'((sum_left + 13'd8) >> 4);
            default: return 8'd128;
        endcase
    endfunction

    function automatic logic [7:0] chroma_dc(
        input logic [63:0] top, left,
        input logic have_top, have_left,
        input logic [1:0] tile
    );
        logic use_top, use_left;
        logic [10:0] sum_top, sum_left;
        use_top = have_top && (!have_left || tile != 2'd2);
        use_left = have_left && (!have_top || tile != 2'd1);
        sum_top = {1'b0, sum4(tile[0] ? top[63:32] : top[31:0])};
        sum_left = {1'b0, sum4(tile[1] ? left[63:32] : left[31:0])};
        case ({use_top, use_left})
            2'b11: return 8'((sum_top + sum_left + 11'd4) >> 3);
            2'b10: return 8'((sum_top + 11'd2) >> 2);
            2'b01: return 8'((sum_left + 11'd2) >> 2);
            default: return 8'd128;
        endcase
    endfunction

    assign top_available = mb_y != 0;
    assign left_available = mb_x != 0;
    assign is_luma = !sample_index[8];
    assign is_v = sample_index[6];
    assign chroma_tile = {sample_index[5], sample_index[2]};
    assign predicted = is_luma ? pred_y : (is_v ? pred_v[chroma_tile] : pred_u[chroma_tile]);
    assign error = pixel_data >= predicted ? pixel_data - predicted : predicted - pixel_data;
    assign start_ready = !reset && state == IDLE;
    assign pixel_ready = !reset && state == LOAD;
    assign final_block = mb_x == 7'd119 && mb_y == 7'd67;

    assign bit_source = state == CODE || state == ALIGN || state == RBSP_STOP || state == RBSP_ALIGN;
    assign bit_value = state == CODE ? codeword[code_bits - 1'b1] : state == RBSP_STOP;
    assign raw_valid = state == HEADER || state == PCM || (bit_source && partial_bits == 3'd7);
    always_comb begin
        case (state)
            HEADER: raw_byte = idr_id ? Header1[header_index] : Header0[header_index];
            PCM: raw_byte = samples[sample_index];
            default: raw_byte = {partial, bit_value};
        endcase
    end
    assign escaped = state != HEADER && zeros == 2 && raw_byte < 4;
    assign byte_data = escaped ? 8'h03 : raw_byte;
    assign byte_valid = !reset && raw_valid;
    assign byte_last = byte_valid && !escaped && (state == RBSP_STOP || state == RBSP_ALIGN);
    assign raw_consumed = byte_valid && byte_ready && !escaped;
    assign bit_consumed = bit_source && (!raw_valid || raw_consumed);
    assign finish_block = (state == CODE && bit_consumed && code_bits == 1 && !use_pcm) ||
                          (state == PCM && raw_consumed && sample_index == 9'd383);

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            idr_id <= 0;
            zeros <= 0;
            partial <= 0;
            partial_bits <= 0;
        end else begin
            if (byte_valid && byte_ready) begin
                if (byte_data != 0) zeros <= 0;
                else if (zeros != 2) zeros <= zeros + 1'b1;
            end
            if (bit_consumed) begin
                partial <= {partial[5:0], bit_value};
                partial_bits <= partial_bits + 1'b1;
                if (partial_bits == 3'd7) partial <= 0;
            end
            case (state)
                IDLE: if (start_valid) begin
                    state <= HEADER;
                    header_index <= 0;
                    mb_x <= 0;
                    mb_y <= 0;
                    zeros <= 0;
                end
                HEADER: if (raw_consumed) begin
                    if (header_index == HeaderIndexBits'(HeaderBytes - 1)) begin
                        partial <= idr_id ? HeaderBits1 : HeaderBits0;
                        partial_bits <= idr_id ? HeaderCount1 : HeaderCount0;
                        state <= PREDICT;
                    end else header_index <= header_index + 1'b1;
                end
                PREDICT: begin
                    pred_y <= luma_dc(top_y[mb_x], left_y, top_available, left_available);
                    for (int tile = 0; tile < 4; tile++) begin
                        pred_u[tile] <= chroma_dc(top_u[mb_x], left_u, top_available, left_available, 2'(tile));
                        pred_v[tile] <= chroma_dc(top_v[mb_x], left_v, top_available, left_available, 2'(tile));
                    end
                    n_high <= (top_available && top_pcm[mb_x]) || (left_available && left_pcm);
                    use_pcm <= 0;
                    sample_index <= 0;
                    state <= LOAD;
                end
                LOAD: if (pixel_valid) begin
                    samples[sample_index] <= pixel_data;
                    if (error > MAX_ERROR) use_pcm <= 1;
                    if (is_luma) begin
                        if (sample_index[7:4] == 4'd15) bottom_y[8*sample_index[3:0] +: 8] <= pixel_data;
                        if (sample_index[3:0] == 4'd15) right_y[8*sample_index[7:4] +: 8] <= pixel_data;
                    end else if (is_v) begin
                        if (sample_index[5:3] == 3'd7) bottom_v[8*sample_index[2:0] +: 8] <= pixel_data;
                        if (sample_index[2:0] == 3'd7) right_v[8*sample_index[5:3] +: 8] <= pixel_data;
                    end else begin
                        if (sample_index[5:3] == 3'd7) bottom_u[8*sample_index[2:0] +: 8] <= pixel_data;
                        if (sample_index[2:0] == 3'd7) right_u[8*sample_index[5:3] +: 8] <= pixel_data;
                    end
                    if (sample_index == 9'd383) state <= WRITE_EDGES;
                    else sample_index <= sample_index + 1'b1;
                end
                WRITE_EDGES: begin
                    top_pcm[mb_x] <= use_pcm;
                    left_pcm <= use_pcm;
                    top_y[mb_x] <= use_pcm ? bottom_y : {16{pred_y}};
                    left_y <= use_pcm ? right_y : {16{pred_y}};
                    top_u[mb_x] <= use_pcm ? bottom_u : {{4{pred_u[3]}}, {4{pred_u[2]}}};
                    left_u <= use_pcm ? right_u : {{4{pred_u[3]}}, {4{pred_u[1]}}};
                    top_v[mb_x] <= use_pcm ? bottom_v : {{4{pred_v[3]}}, {4{pred_v[2]}}};
                    left_v <= use_pcm ? right_v : {{4{pred_v[3]}}, {4{pred_v[1]}}};
                    // I_PCM ue(25), or I16x16 DC/chroma DC/qp_delta zero and coeff_token zero.
                    codeword <= use_pcm ? 13'd26 : (n_high ? 13'b0010011000011 : 13'b00100111);
                    code_bits <= use_pcm ? 4'd9 : (n_high ? 4'd13 : 4'd8);
                    sample_index <= 0;
                    state <= CODE;
                end
                CODE: if (bit_consumed) begin
                    code_bits <= code_bits - 1'b1;
                    if (code_bits == 1 && use_pcm) state <= partial_bits == 3'd7 ? PCM : ALIGN;
                end
                ALIGN: if (raw_consumed) state <= PCM;
                PCM: if (raw_consumed) sample_index <= sample_index + 1'b1;
                RBSP_STOP: if (bit_consumed && !raw_consumed) state <= RBSP_ALIGN;
                RBSP_ALIGN: ;
                default: state <= IDLE;
            endcase
            if (finish_block) begin
                if (final_block) state <= RBSP_STOP;
                else begin
                    state <= PREDICT;
                    mb_x <= mb_x + 1'b1;
                    if (mb_x == 7'd119) begin
                        mb_x <= 0;
                        mb_y <= mb_y + 1'b1;
                    end
                end
            end
            if (byte_last && byte_ready) begin
                state <= IDLE;
                idr_id <= !idr_id;
            end
        end
    end
endmodule
