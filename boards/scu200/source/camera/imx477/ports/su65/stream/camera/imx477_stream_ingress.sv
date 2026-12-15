`timescale 1ns/1ps

// The ISP cannot pause for the encoder. Absorb short bursts in a line FIFO,
// cancel a damaged picture, and wait for a fresh SOF after it is retired.
module imx477_stream_ingress #(
    parameter int WIDTH = 1920,
    parameter int HEIGHT = 1080,
    parameter int CODED_HEIGHT = 1088,
    parameter int FIFO_AW = 12,
    parameter int TIMEOUT_CYCLES = 12500000
) (
    input logic clk, reset,
    input logic word_valid, word_sof, word_eol, camera_fault,
    input logic [31:0] word_data,
    input logic [63:0] word_frame_id, word_capture_ticks,
    output logic pixel_valid, source_valid, source_good, error,
    output logic [1:0] pixel_plane,
    output logic [10:0] pixel_x, pixel_y,
    output logic [31:0] pixel_data,
    output logic [63:0] source_frame_id, source_capture_ticks,
    input logic pixel_ready, source_ready
);
    typedef enum logic [1:0] {WAIT_SOF, ACTIVE, DRAIN, FAILED} state_t;
    state_t state;
    localparam int TIMER_W = $clog2(TIMEOUT_CYCLES+1);
    logic [TIMER_W-1:0] timer;
    logic [10:0] row;
    logic [FIFO_AW-1:0] wr_ptr, rd_ptr;
    logic [FIFO_AW:0] count;
    (* ram_style = "block" *) logic [33:0] pairs [0:(1<<FIFO_AW)-1];
    logic [33:0] pair_q;
    logic pair_valid;
    wire pair_ready, planar_valid, planar_good;

    wire start = state == WAIT_SOF && word_valid && word_sof;
    wire selected = start || (state == ACTIVE && word_valid);
    wire timeout = state == ACTIVE && timer == TIMER_W'(TIMEOUT_CYCLES);
    wire fault = timeout || (selected && (camera_fault || count[FIFO_AW] ||
                                          (state == ACTIVE && word_sof)));
    wire enqueue = !reset && selected && !fault;
    wire fetch = count != 0 && (!pair_valid || pair_ready);
    wire retire = source_valid && source_ready;

    // Qualify the last pixel through source_valid. A bad verdict cancels
    // the whole picture, including any pending pixel stalled on pixel_ready.
    assign source_valid = !reset && (state == FAILED || planar_valid);
    assign source_good = source_valid && state == DRAIN && planar_good;
    assign error = source_valid && !source_good;

    always_ff @(posedge clk) begin
        if (enqueue) pairs[wr_ptr] <= {word_sof, word_eol, word_data};
        if (fetch) pair_q <= pairs[rd_ptr];
        if (reset || retire || fault) begin
            count <= 0;
            wr_ptr <= 0;
            rd_ptr <= 0;
            pair_valid <= 0;
        end else begin
            if (fetch || pair_ready) pair_valid <= fetch;
            if (fetch) rd_ptr <= rd_ptr + 1'b1;
            if (enqueue) wr_ptr <= wr_ptr + 1'b1;
            case ({enqueue,fetch})
                2'b10: count <= count + 1'b1;
                2'b01: count <= count - 1'b1;
                default: ;
            endcase
        end
    end

    always_ff @(posedge clk) begin
        if (reset || retire) begin
            state <= WAIT_SOF;
            row <= 0;
            timer <= 0;
        end else if (fault) state <= FAILED;
        else if (start || state == ACTIVE) begin
            timer <= timer + 1'b1;
            state <= ACTIVE;
            if (enqueue && word_eol) begin
                row <= row + 1'b1;
                if (row == 11'(HEIGHT-1)) state <= DRAIN;
            end
        end
        if (reset) begin
            source_frame_id <= 0;
            source_capture_ticks <= 0;
        end else if (start) begin
            source_frame_id <= word_frame_id;
            source_capture_ticks <= word_capture_ticks;
        end
    end

    imx477_av1_source #(.WIDTH(WIDTH), .HEIGHT(HEIGHT), .CODED_HEIGHT(CODED_HEIGHT)) planar (
        .clk, .reset(reset || state == FAILED), .capture_open(1'b1),
        .in_valid(pair_valid), .in_ready(pair_ready), .in_sof(pair_q[33]), .in_eol(pair_q[32]),
        .in_fault(1'b0), .in_data(pair_q[31:0]),
        .pixel_valid, .pixel_ready, .pixel_plane, .pixel_x, .pixel_y, .pixel_data,
        .source_valid(planar_valid), .source_good(planar_good), .source_ready
    );
endmodule
