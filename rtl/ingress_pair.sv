`timescale 1ns/1ps
// LPC7 host playback only. Input is padded I420 in AV1 block order.
module ingress_pair #(
    parameter bit WITH_DDR = 1,
    parameter bit WITH_CAMERA = 1,
    parameter integer CAMERA_WORDS = 8192
) (
    input  logic clk, reset, fault,
    input  logic frame_valid,
    output logic frame_ready,
    input  logic [1:0] frame_mode,             // 0 host, 1 DDR, 2 YUYV
    input  logic [63:0] frame_id, capture_ticks,
    input  logic [31:0] base_addr,
    input  logic host_valid, host_last,
    output logic host_ready,
    input  logic [31:0] host_data,
    input  logic camera_valid, camera_last,
    output logic camera_ready,
    input  logic [63:0] camera_data,
    output logic [15:0] queued_words,
    output logic arvalid,
    input  logic arready,
    output logic [31:0] araddr,
    output logic [7:0] arlen,
    output logic [2:0] arsize,
    output logic [1:0] arburst,
    input  logic rvalid,
    output logic rready,
    input  logic [255:0] rdata,
    input  logic [1:0] rresp,
    input  logic rlast,
    output logic out_valid, out_last, out_key,
    input  logic out_ready,
    output logic [63:0] out_data,
    input logic pilot_ready,
    output logic pilot_valid, pilot_last,
    output logic [7:0] pilot_byte, pilot_q,
    output logic input_certified,
    output logic error
);
    localparam logic [1:0] HOST=0, DDR=1, CAMERA=2;
    typedef enum logic [2:0] {IDLE, VISIBLE, PAD, MARKER, DRAIN} phase_t;
    phase_t state;
    logic [1:0] mode;
    logic [63:0] id_q, ticks_q;
    logic cam_closed, bad;
    wire cam_in_ready, cam_valid, cam_last, cam_error;
    wire [31:0] cam_data;
    wire ddr_start_ready, ddr_valid, ddr_last, ddr_error;
    wire [31:0] ddr_data;
    wire pair_error, pair_valid, pair_last, source_ready, pixel_ready;
    wire [67:0] pair_data;
    logic pixel_valid;
    logic [1:0] plane, pixel_plane;
    logic [10:0] x, y, pixel_x, pixel_y;
    logic [31:0] pixel_data;

    assign input_certified = run && (state == MARKER || state == DRAIN);
    assign error = bad || pair_error || ddr_error || cam_error;
    wire run = !reset && !error && !fault;
    assign frame_ready = run && state == IDLE &&
                         (frame_mode != DDR || !WITH_DDR || ddr_start_ready);
    wire start = frame_ready && frame_valid;
    wire visible = state == VISIBLE;
    wire feeding = run && (visible || state == PAD);
    wire can_load = feeding && (!pixel_valid || pixel_ready);
    wire cam_open = run && visible && mode == CAMERA && !cam_closed;
    assign camera_ready = cam_open && cam_in_ready;
    assign host_ready = can_load && mode == HOST;

    if (WITH_CAMERA) begin : live
        wire converted_valid, converted_ready, converted_last;
        wire [31:0] converted_data;
        yuyv420 convert (
            .clk, .reset, .in_valid(cam_open && camera_valid), .in_ready(cam_in_ready),
            .in_data(camera_data), .in_last(camera_last),
            .out_valid(converted_valid), .out_ready(converted_ready),
            .out_data(converted_data), .out_last(converted_last), .error(cam_error)
        );
        // Spend the large FIFO on 12 bits/pixel instead of the 16-bit input.
        // A separate shallow clock-crossing FIFO is still needed at the pins.
        camera_fifo #(.WORDS(CAMERA_WORDS)) queue (
            .clk, .reset, .in_valid(converted_valid), .in_ready(converted_ready),
            .in_data(converted_data), .in_last(converted_last), .occupancy(queued_words),
            .out_valid(cam_valid), .out_ready(can_load && visible && mode == CAMERA),
            .out_data(cam_data), .out_last(cam_last)
        );
    end else begin : no_camera
        assign {cam_in_ready,cam_valid,cam_last,cam_error,cam_data,queued_words} = '0;
    end
    if (WITH_DDR) begin : stored
        i420_ddr_read reader (
            .clk, .reset, .start_valid(start && frame_mode == DDR),
            .abort(fault || bad || pair_error || cam_error),
            .start_ready(ddr_start_ready), .base_addr,
            .arvalid, .arready, .araddr, .arlen, .arsize, .arburst,
            .rvalid, .rready, .rdata, .rresp, .rlast,
            .out_valid(ddr_valid), .out_ready(can_load && mode == DDR),
            .out_data(ddr_data), .out_last(ddr_last), .error(ddr_error)
        );
    end else begin : no_ddr
        assign {arvalid,araddr,arlen,arsize,arburst,rready} = '0;
        assign {ddr_start_ready,ddr_valid,ddr_last,ddr_error,ddr_data} = '0;
    end

    // Each block carries 64 Y, 16 U and 16 V words.
    // The word and block counters also validate neutral padding.
    logic [6:0] word_index;
    logic [12:0] block_index;
    wire is_pad = block_index >= 13'd7680 && block_index[3] && block_index[1] &&
        (word_index < 64 ? word_index[5] : word_index[3]);
    wire source_valid = run && state == MARKER && !pixel_valid;
    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            bad <= 0;
            pixel_valid <= 0;
        end else if (fault) bad <= 1;
        else if (!error) begin
            if (pixel_ready) pixel_valid <= 0;
            if (start) begin
                mode <= frame_mode;
                id_q <= frame_id;
                ticks_q <= capture_ticks;
                state <= VISIBLE;
                word_index <= 0;
                block_index <= 0;
                cam_closed <= 1;
                if (frame_mode != HOST) bad <= 1;
            end
            if (host_ready && host_valid) begin
                pixel_valid <= 1;
                pixel_data <= host_data;
                pixel_x <= {4'b0,word_index};
                pixel_y <= block_index[10:0];
                pixel_plane <= word_index < 64 ? 0 : word_index < 80 ? 1 : 2;
                if (host_last != (block_index == 8159 && word_index == 95) ||
                    (is_pad && host_data != 32'h80808080)) bad <= 1;
                if (word_index == 95) begin
                    word_index <= 0;
                    block_index <= block_index+1'b1;
                    if (block_index == 8159) state <= MARKER;
                end else word_index <= word_index+1'b1;
            end
            if (source_valid && source_ready) state <= DRAIN;
            if (out_valid && out_ready && out_last) state <= IDLE;
        end
    end

    // A fault invalidates any partially written result. Reset the whole
    // pipeline after draining outstanding bus transactions before retrying.
    stream_pair pair (
        .clk, .reset, .pattern(1'b0), .pixel_valid(run && pixel_valid),
        .pixel_ready, .pixel_x, .pixel_y, .pixel_plane, .pixel_data,
        .source_valid, .source_ready, .source_good(1'b1),
        .source_frame_id(id_q), .source_capture_ticks(ticks_q), .capture_open(),
        .byte_valid(pair_valid), .byte_data(pair_data), .byte_ready(run && out_ready),
        .pilot_ready,
        .pilot_valid, .pilot_last, .pilot_byte, .pilot_q,
        .byte_key(out_key), .byte_last(pair_last), .error(pair_error)
    );
    assign out_valid = run && pair_valid;
    assign out_data = pair_data[63:0];
    assign out_last = out_valid && pair_last;
endmodule
