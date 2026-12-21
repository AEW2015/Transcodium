`define LATTICE_LUT4
`timescale 1ns/1ps
// An accepted transfer advances the I420 tap and every selected encoder.
// The coded streams retire independently.
`define LATTICE_AV1_ONLY
module stream_pair (
    input logic clk, reset, pattern,
    input logic pixel_valid,
    input logic [1:0] pixel_plane,
    input logic [10:0] pixel_x, pixel_y,
    input logic [31:0] pixel_data,
    output logic pixel_ready,
    input logic source_valid, source_good,
    output logic source_ready,
    input logic [63:0] source_frame_id, source_capture_ticks,
    output logic capture_open,
    output logic byte_valid, byte_last, byte_key,
    output logic [67:0] byte_data,
    input logic byte_ready,
    input logic pilot_ready,
    output logic pilot_valid, pilot_last,
    output logic [7:0] pilot_byte, pilot_q,
    output logic error
);
    wire [3:0] coarse;
    logic [3:0] f_request,f_ready,f_out,f_row,i_request,i_ready,i_out,q_out,q_dc;
    logic signed [17:0] f_data [0:3][0:15],i_data [0:3][0:15];
    logic signed [17:0] f_result [0:15],i_result [0:15];
    logic signed [17:0] q_level [0:7],q_dequant [0:7];
    logic [8:0] q_cutoff [0:3][0:7];
    logic [3:0] in_valid,in_first,in_last,in_key,in_abort,in_ready,seen,src;
    logic [31:0] in_data;
    logic [3:0] start,available,row_valid;
    logic [1:0] plane [0:3];
    logic [127:0] pixels, pilot_pixels, scale720_pixels;
    logic [10:0] block_x [0:3], block_y [0:3];
    logic shared_ready, scaler_ready, pilot_available, scaler_valid;
    logic scale720_ready, scale720_available, scale720_valid;
    scale720 fifth (
        .clk, .reset(reset||retired), .accept(pixel_valid && pixel_ready),
        .pixel_plane, .pixel_word(pixel_x[6:0]), .pixel_data,
        .ready(scale720_ready), .available(scale720_available),
        .start(start[2]), .plane(plane[2]), .block_x(block_x[2]), .block_y(block_y[2]),
        .row_valid(scale720_valid), .pixels(scale720_pixels)
    );
    assign pixel_ready = shared_ready && scaler_ready && scale720_ready;
    pilot_scaler pilot (
        .clk, .reset(reset||retired), .accept(pixel_valid && pixel_ready),
        .pixel_plane, .pixel_word(pixel_x[6:0]), .pixel_data,
        .ready(scaler_ready), .available(pilot_available),
        .start(start[3]), .plane(plane[3]), .block_x(block_x[3]), .block_y(block_y[3]),
        .row_valid(scaler_valid), .pixels(pilot_pixels)
    );
    wire invalid, complete;
    wire retired = byte_valid && byte_last && byte_ready;
    wire [3:0] present = 4'b1111;
    assign capture_open = !reset && !error && !(&seen);
    assign source_ready = &(seen|src|~present) && !(&(seen|~present));
    always_ff @(posedge clk)
        if(reset || retired) seen<=0; else seen<=seen|src;
    quad_store shared_pixels (.present(present & 4'b0011),.clk,.reset(reset||retired),
        .pixel_valid(pixel_valid && scaler_ready && scale720_ready),.pixel_ready(shared_ready),.pixel_plane,
        .pixel_x,.pixel_y,.pixel_data,.invalid,.complete,.available,.row_valid,.pixels,.start(start & 4'b0011),.plane);
    su65_shared_transforms arithmetic (.coarse,.clk,.reset,.f_request,.f_row,.f_ready,.f_data,.f_out,.f_result,
        .i_request,.i_ready,.i_data,.i_out,.i_result,.q_cutoff,.q_dc,.q_out,.q_level,.q_dequant);
    for (genvar k=0;k<4;k++) begin : streams
        su65_av1_stream #(.STREAM(k),.RATE_ENABLE(1),.KEY_PERIOD(1),
            .WIDTH(k==3 ? 960 : k==2 ? 1280 : 1920), .HEIGHT(k==3 ? 576 : k==2 ? 768 : 1088),
            .RATE_TILE_BUDGET(k==0 ? 33192 : k==1 ? 24864 : k==2 ? 16560 : 8100)) encoder (
            .coarse(coarse[k]),
            .clk,.reset(reset||!present[k]||seen[k]),.active_event(1'b1),
            .invalid,.complete,.available(k==3 ? pilot_available : k==2 ? scale720_available : available[k]),
            .row_valid(k==3 ? scaler_valid : k==2 ? scale720_valid : row_valid[k]),.pixels(k==3 ? pilot_pixels : k==2 ? scale720_pixels : pixels),
            .block_x(block_x[k]),.block_y(block_y[k]),
            .start(start[k]),.plane(plane[k]),
            .source_valid(source_valid && !seen[k]),.source_good,.source_ready(src[k]),
            .byte_valid(in_valid[k]),.byte_first(in_first[k]),.byte_last(in_last[k]),
            .byte_abort(in_abort[k]),.byte_data(in_data[8*k+:8]),.byte_key(in_key[k]),.byte_ready(in_ready[k]),
            .rate_budget_valid(1'b0),.rate_force_minimal(1'b0),.rate_tile_budget(20'd0),
            .f_request(f_request[k]),.f_row(f_row[k]),.f_data(f_data[k]),.f_ready(f_ready[k]),
            .i_request(i_request[k]),.i_data(i_data[k]),.i_ready(i_ready[k]),
            .q_cutoff(q_cutoff[k]),.q_dc(q_dc[k]),.f_out(f_out[k]),.i_out(i_out[k]),.q_out(q_out[k]),
            .f_result,.i_result,.q_level,.q_dequant);
    end
    wire split = source_capture_ticks[1];
    assign pilot_valid = split && in_valid[3] && !in_abort[3] && mux_ready[3];
    assign pilot_last = in_last[3];
    assign pilot_byte = in_data[31:24];
    assign pilot_q = coarse[3] ? 8'd160 : 8'd120;
    wire [3:0] mux_ready;
    assign in_ready = {mux_ready[3] && (!split || pilot_ready || in_abort[3]), mux_ready[2:0]};
    wire [3:0] mux_valid = {in_valid[3] && (!split || pilot_ready || in_abort[3]), in_valid[2:0]};
    quad_mux mux (.coarse,.present,.clk,.reset,.frame_id(source_frame_id),.capture_ticks(source_capture_ticks),
        .in_valid(mux_valid),.in_first,.in_last,.in_key,.in_abort,.in_data,.in_ready(mux_ready),
        .skip_pilot(split),
        .byte_valid,.byte_ready,.byte_last,.byte_key,.byte_data,.error);
endmodule
