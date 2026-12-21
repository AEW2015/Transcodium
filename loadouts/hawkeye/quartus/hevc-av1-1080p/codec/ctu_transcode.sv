// One-clock diagnostic for a restricted HEVC picture through the NV12 scaler
// and the autonomous AV1 intra encoder. The encoder receives the top-left
// 8x8 crop of each reduced picture.
module ctu_transcode #(
    parameter bit TWO_CTU_ROWS = 0,
    localparam int ADDR_BITS = TWO_CTU_ROWS ? 14 : 11
) (
    input logic clk, rst,
    input logic s_valid, s_last,
    input logic [7:0] s_data,
    output logic s_ready,
    output logic byte_valid, byte_last,
    input logic byte_ready,
    output logic [7:0] byte_data,
    output logic done_valid,
    input logic done_ready,
    output logic [7:0] status,
    output logic [7:0] recon_y, recon_u, recon_v,
    output logic verified_pixel_valid,
    output logic [ADDR_BITS-1:0] verified_pixel_addr,
    output logic [7:0] verified_pixel_data
);
    typedef enum logic [2:0] {DECODE, SCALE_START, SCALE, ENCODE, DONE} state_t;
    localparam int WIDTH = TWO_CTU_ROWS ? 128 : 32;
    localparam int HEIGHT = TWO_CTU_ROWS ? 64 : 32;
    localparam int LUMA_BYTES = WIDTH * HEIGHT;
    localparam int CHROMA_BYTES = LUMA_BYTES / 4;
    localparam int OUTPUT_PITCH = WIDTH / 2;
    localparam int OUTPUT_SHIFT = $clog2(OUTPUT_PITCH);
    state_t state;
    logic active_bank;
    logic [7:0] picture [2][LUMA_BYTES + 2*CHROMA_BYTES];
    logic [7:0] crop [96];
    logic [6:0] crop_index;
    logic dec_s_ready, dec_done;
    logic [7:0] dec_status;
    logic scale_ready, scale_done, scale_error;
    logic req_valid, req_ready, req_uv, req_last;
    logic pair_valid, pair_ready, pair_uv, pair_last;
    logic [ADDR_BITS-1:0] req_top, req_bottom, req_dst, pair_dst, wr_addr;
    logic [31:0] pair_top, pair_bottom;
    logic wr_valid;
    logic [15:0] wr_data;
    logic enc_ready, enc_valid, enc_last, enc_error;

    assign s_ready = !rst && state == DECODE && dec_s_ready;
    assign done_valid = !rst && state == DONE;
    assign byte_valid = !rst && state == ENCODE && enc_valid;
    assign byte_last = byte_valid && enc_last;

    hevc_annexb_ctu #(.TWO_CTU_ROWS(TWO_CTU_ROWS)) decoder (
        .clk(clk), .rst(rst), .s_valid(s_valid && state == DECODE), .s_last(s_last),
        .s_data(s_data), .s_ready(dec_s_ready),
        .ref_addr(), .ref_sample(picture[active_bank][verified_pixel_addr]), .pixel_valid(verified_pixel_valid),
        .pixel_ready(state == DECODE), .pixel_addr(verified_pixel_addr),
        .pixel_sample(verified_pixel_data), .done_valid(dec_done), .done_ready(state == DECODE),
        .status(dec_status), .slice_qp(), .slice_poc(), .slice_inter(),
        .cabac_bits_used(), .cabac_bytes_received()
    );

    nv12_down2 #(.ADDR_BITS(ADDR_BITS)) scaler (
        .clk(clk), .rst(rst), .cmd_valid(state == SCALE_START), .cmd_ready(scale_ready),
        .cmd_width(16'(WIDTH)), .cmd_height(16'(HEIGHT)), .src_y('0), .src_uv(ADDR_BITS'(LUMA_BYTES)),
        .dst_y('0), .dst_uv(ADDR_BITS'(CHROMA_BYTES)), .src_y_pitch(WIDTH), .src_uv_pitch(WIDTH),
        .dst_y_pitch(OUTPUT_PITCH), .dst_uv_pitch(OUTPUT_PITCH), .req_valid(req_valid), .req_ready(req_ready),
        .req_top(req_top), .req_bottom(req_bottom), .req_dst(req_dst), .req_uv(req_uv),
        .req_last(req_last), .pair_valid(pair_valid), .pair_ready(pair_ready),
        .pair_top(pair_top), .pair_bottom(pair_bottom), .pair_dst(pair_dst),
        .pair_uv(pair_uv), .pair_last(pair_last), .wr_valid(wr_valid), .wr_ready(1'b1),
        .wr_addr(wr_addr), .wr_data(wr_data), .done_valid(scale_done),
        .done_error(scale_error), .done_ready(state == SCALE)
    );

    function automatic logic [31:0] read_word(input logic [ADDR_BITS-1:0] address, input logic uv);
        logic [ADDR_BITS-1:0] u_addr, v_addr;
        if (uv) begin
            u_addr = ADDR_BITS'(LUMA_BYTES) + ((address - ADDR_BITS'(LUMA_BYTES)) >> 1);
            v_addr = u_addr + ADDR_BITS'(CHROMA_BYTES);
            return {picture[active_bank][v_addr+1'b1], picture[active_bank][u_addr+1'b1],
                    picture[active_bank][v_addr], picture[active_bank][u_addr]};
        end
        return {picture[active_bank][address+ADDR_BITS'(3)], picture[active_bank][address+ADDR_BITS'(2)],
                picture[active_bank][address+1'b1], picture[active_bank][address]};
    endfunction

    assign req_ready = !rst && (!pair_valid || pair_ready);
    always_ff @(posedge clk) begin
        if (rst) pair_valid <= 0;
        else if (req_ready) begin
            pair_valid <= req_valid;
            if (req_valid) begin
                pair_top <= read_word(req_top, req_uv);
                pair_bottom <= read_word(req_bottom, req_uv);
                pair_dst <= req_dst;
                pair_uv <= req_uv;
                pair_last <= req_last;
            end
        end
    end

    av1_dc_intra8 encoder (
        .clk(clk), .rst(rst), .pixel_valid(state == ENCODE && crop_index < 96),
        .pixel_ready(enc_ready), .pixel(crop[crop_index]),
        .byte_valid(enc_valid), .byte_ready(state == ENCODE && byte_ready),
        .byte_data(byte_data), .byte_last(enc_last), .recon_y(recon_y),
        .recon_u(recon_u), .recon_v(recon_v), .error(enc_error)
    );

    logic [5:0] y_address;
    logic [3:0] uv_address;
    assign y_address = {wr_addr[OUTPUT_SHIFT+:3], wr_addr[2:0]};
    assign uv_address = {wr_addr[OUTPUT_SHIFT+:2], wr_addr[2:1]};
    always_ff @(posedge clk) begin
        if (!rst && state == DECODE && verified_pixel_valid)
            picture[!active_bank][verified_pixel_addr] <= verified_pixel_data;
        if (!rst && state == SCALE && wr_valid) begin
            if (wr_addr < ADDR_BITS'(8*OUTPUT_PITCH) && wr_addr[OUTPUT_SHIFT-1:3] == '0) begin
                crop[{1'b0,y_address}] <= wr_data[7:0];
                crop[{1'b0,y_address}+1'b1] <= wr_data[15:8];
            end
            if (wr_addr >= ADDR_BITS'(CHROMA_BYTES) &&
                wr_addr < ADDR_BITS'(CHROMA_BYTES + 4*OUTPUT_PITCH) &&
                wr_addr[OUTPUT_SHIFT-1:3] == '0) begin
                crop[7'd64 + {3'b0,uv_address}] <= wr_data[7:0];
                crop[7'd80 + {3'b0,uv_address}] <= wr_data[15:8];
            end
        end
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= DECODE;
            active_bank <= 0;
            status <= 0;
            crop_index <= 0;
        end else case (state)
            DECODE: if (dec_done) begin
                status <= dec_status;
                if (dec_status != 0) begin
                    state <= DONE;
                end else begin
                    active_bank <= !active_bank;
                    state <= SCALE_START;
                end
            end
            SCALE_START: if (scale_ready) state <= SCALE;
            SCALE: if (scale_done) begin
                crop_index <= 0;
                if (scale_error) begin status <= 8'hf0; state <= DONE; end
                else state <= ENCODE;
            end
            ENCODE: if (enc_error) begin status <= 8'hf1; state <= DONE; end
                    else begin
                        if (crop_index < 96 && enc_ready) crop_index <= crop_index + 1'b1;
                        if (byte_last && byte_ready) state <= DONE;
                    end
            DONE: if (done_ready) state <= DECODE;
            default: state <= DECODE;
        endcase
    end
endmodule
