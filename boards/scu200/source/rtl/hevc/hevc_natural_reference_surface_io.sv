`timescale 1ns/1ps

// Bridge three independently reconstructed component streams to the
// existing two-bank pitched surface and ordered NV12 reader.
module hevc_natural_reference_surface_io #(
    parameter int WIDTH = 3840,
    parameter int HEIGHT = 2160,
    parameter int Y_PITCH = 4096,
    parameter int C_PITCH = 2048,
    parameter int SLOT_STRIDE = 16*1024*1024
) (
    input logic clk, reset,
    input logic picture_valid,
    output logic picture_ready,
    input logic result_valid, result_supported, planes_idle,
    output logic result_ready, result_qualified,
    input logic alias_valid, alias_supported,
    input logic [15:0] alias_epoch,
    output logic alias_ready, reference_valid, reference_bank,
    output logic [15:0] reference_epoch,

    input logic [2:0] plane_valid,
    output logic [2:0] plane_ready,
    input logic [2:0][12:0] plane_x, plane_y,
    input logic [2:0][31:0] plane_data,

    output logic info_valid, info_supported,
    input logic info_ready,
    output logic pixel_valid, pixel_uv, pixel_last,
    input logic pixel_ready,
    output logic [31:0] pixel_data,

    output logic write_valid, write_flush,
    input logic write_ready, write_idle, memory_error,
    output logic [31:0] write_addr, write_data,
    output logic read_valid, read_invalidate,
    input logic read_ready, read_rsp_valid,
    output logic [31:0] read_addr,
    output logic read_rsp_ready,
    input logic [31:0] read_rsp_data
);
    localparam int LUMA_WORDS = WIDTH*HEIGHT/4;
    localparam int CHROMA_WORDS = LUMA_WORDS/4;
    localparam int COUNT_BITS = $clog2(LUMA_WORDS+1);

    logic decode_bank, decode_allocated, drain_bank, drain_active;
    logic commit_valid, commit_ready, commit_supported;
    logic [COUNT_BITS-1:0] words [3];
    logic bad_position, locked;
    logic [1:0] turn, selected, held_plane;
    logic selected_valid, primary_ready, in_bounds;
    logic [2:0] buffered_valid;
    logic [2:0][12:0] buffered_x, buffered_y;
    logic [2:0][31:0] buffered_data;
    wire discard = decode_allocated && result_valid &&
                   (!result_supported || bad_position || memory_error);
    wire finishing = decode_allocated && result_valid &&
                     (discard || (planes_idle && buffered_valid == 0));
    wire active_write = !reset && decode_allocated && !finishing;
    wire coordinates_ok = buffered_x[selected][1:0] == 0 && in_bounds;
    wire accept_word = selected_valid && (!coordinates_ok || primary_ready);
    wire drain_done = pixel_valid && pixel_ready && pixel_last;
    assign selected_valid = active_write && buffered_valid[selected];
    assign in_bounds = selected == 0 ? int'(buffered_x[selected]) < WIDTH &&
                                       int'(buffered_y[selected]) < HEIGHT &&
                                       words[selected] < COUNT_BITS'(LUMA_WORDS) :
                                       int'(buffered_x[selected]) < WIDTH/2 &&
                                       int'(buffered_y[selected]) < HEIGHT/2 &&
                                       words[selected] < COUNT_BITS'(CHROMA_WORDS);

    if (WIDTH % 8 != 0 || HEIGHT % 2 != 0 || WIDTH > 8192 || HEIGHT > 8192 ||
        Y_PITCH < WIDTH || C_PITCH < WIDTH/2 ||
        SLOT_STRIDE < HEIGHT*(Y_PITCH+C_PITCH)) begin : invalid_geometry
        initial $fatal(1,"invalid natural surface configuration");
    end

    always_comb begin
        case (turn)
            0: selected = buffered_valid[0] ? 2'd0 : buffered_valid[1] ? 2'd1 : 2'd2;
            1: selected = buffered_valid[1] ? 2'd1 : buffered_valid[2] ? 2'd2 : 2'd0;
            default: selected = buffered_valid[2] ? 2'd2 : buffered_valid[0] ? 2'd0 : 2'd1;
        endcase
        if (locked) selected = held_plane;
    end

    for (genvar plane=0; plane<3; plane++) begin : plane_buffer
        logic head, tail;
        logic [1:0] used;
        logic [57:0] beats [2];
        wire push = plane_valid[plane] && plane_ready[plane];
        wire pop = accept_word && selected == 2'(plane);
        // Occupancy is the only backpressure from this queue to the decoder.
        assign plane_ready[plane] = decode_allocated && used != 2;
        assign buffered_valid[plane] = used != 0;
        assign {buffered_x[plane],buffered_y[plane],buffered_data[plane]} = beats[head];

        always_ff @(posedge clk) begin
            if (push) beats[tail] <= {plane_x[plane],plane_y[plane],plane_data[plane]};
            if (reset || !decode_allocated || discard) begin
                used <= 0;
                head <= 0;
                tail <= 0;
            end else begin
                if (push) tail <= !tail;
                if (pop) head <= !head;
                case ({push,pop})
                    2'b10: used <= used + 1'b1;
                    2'b01: used <= used - 1'b1;
                    default: ;
                endcase
            end
        end
    end

    always_ff @(posedge clk) begin
        if (reset || (picture_valid && picture_ready)) begin
            words[0] <= 0;
            words[1] <= 0;
            words[2] <= 0;
            bad_position <= 0;
            turn <= 0;
            locked <= 0;
        end else if (finishing) begin
            locked <= 0;
        end else if (selected_valid) begin
            locked <= !accept_word;
            held_plane <= selected;
            if (accept_word) begin
                turn <= selected == 2 ? 2'd0 : selected+1'b1;
                if (coordinates_ok) words[selected] <= words[selected]+1'b1;
                else bad_position <= 1;
            end
        end
    end

    assign write_flush = !reset && finishing;
    assign commit_valid = write_flush && write_idle;
    assign result_ready = commit_valid && commit_ready;
    assign result_qualified = commit_supported;
    assign commit_supported = result_supported && planes_idle && !bad_position && !memory_error &&
                              words[0] == COUNT_BITS'(LUMA_WORDS) &&
                              words[1] == COUNT_BITS'(CHROMA_WORDS) &&
                              words[2] == COUNT_BITS'(CHROMA_WORDS);
    assign read_invalidate = info_valid && info_ready && info_supported;

    hevc_reference_picture_banks banks (
        .clk, .reset, .reserve_valid(picture_valid), .reserve_ready(picture_ready),
        .decode_bank, .decode_allocated, .commit_valid, .commit_ready, .commit_supported,
        .alias_valid, .alias_supported, .alias_epoch, .alias_ready,
        .reference_valid, .reference_bank, .reference_epoch,
        .info_valid, .info_ready, .info_supported, .drain_active, .drain_bank, .drain_done
    );

    hevc_pitched_picture_io #(
        .WIDTH(WIDTH), .HEIGHT(HEIGHT), .Y_PITCH(Y_PITCH), .C_PITCH(C_PITCH),
        .SLOT_STRIDE(SLOT_STRIDE), .ELIDE_NEUTRAL_CHROMA(0)
    ) picture_io (
        .clk, .reset, .write_bank(decode_bank),
        .primary_valid(selected_valid && coordinates_ok), .primary_ready,
        .primary_plane(selected), .primary_x(buffered_x[selected]), .primary_y(buffered_y[selected]),
        .primary_data(buffered_data[selected]),
        .cr_valid(1'b0), .cr_ready(), .cr_x(13'd0), .cr_y(13'd0), .cr_data(32'd0),
        .drain_start(read_invalidate), .drain_active, .drain_bank,
        .pixel_valid, .pixel_ready, .pixel_data, .pixel_uv, .pixel_last,
        .write_valid, .write_ready, .write_addr, .write_data,
        .read_valid, .read_ready, .read_addr, .read_rsp_valid, .read_rsp_ready, .read_rsp_data
    );
endmodule
