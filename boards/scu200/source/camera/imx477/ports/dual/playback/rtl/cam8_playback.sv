`timescale 1ns/1ps
// Diagnostic source only. The AXI port and camera output both run at 187.5 MHz.
// Preload each slot with 1,036,800 Y0 Cb Y1 Cr words in visible raster order.
// Duplicate each I420 chroma row when packing the two Y rows. The camera
// planarizer performs the vertical average and adds the neutral padding.
//
// Accept start only with ready, once per requested frame (6,250,000 clocks at
// 30 Hz). The first word is sampled exactly PREROLL_CYCLES edges later. This
// deliberate fill interval absorbs initial LPDDR latency. Subsequent words pause
// when word_ready is low. Propagate a sticky fault to queue recovery.
// reset is the synchronous bus reset. If aborting in flight, drain the bus or
// reset the AXI interconnect with this module before issuing another command.
module cam8_playback #(
    parameter int PREROLL_CYCLES = 16384,
    parameter int PRIME_BEATS = 256
) (
    (* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 clk CLK",
       X_INTERFACE_PARAMETER = "XIL_INTERFACENAME clk, ASSOCIATED_BUSIF M_AXI, ASSOCIATED_RESET reset, FREQ_HZ 187500000" *)
    input logic clk,
    (* X_INTERFACE_INFO = "xilinx.com:signal:reset:1.0 reset RST",
       X_INTERFACE_PARAMETER = "XIL_INTERFACENAME reset, POLARITY ACTIVE_HIGH" *)
    input logic reset,
    input logic start, word_ready,
    input logic [7:0] frame_index,
    output logic ready, busy, done, fault, underflow, protocol_fault,
    output logic word_valid, word_sof, word_eol,
    output logic [31:0] word_data,
    output logic [63:0] word_frame_id, word_capture_ticks,

    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI ARVALID" *)
    output logic arvalid,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI ARREADY" *)
    input logic arready,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI ARADDR",
       X_INTERFACE_PARAMETER = "XIL_INTERFACENAME M_AXI, PROTOCOL AXI4, READ_WRITE_MODE READ_ONLY, ADDR_WIDTH 64, DATA_WIDTH 256, NUM_READ_OUTSTANDING 1, MAX_BURST_LENGTH 16, SUPPORTS_NARROW_BURST 0" *)
    output logic [63:0] araddr,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI ARLEN" *)
    output logic [7:0] arlen,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI ARSIZE" *)
    output logic [2:0] arsize,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI ARBURST" *)
    output logic [1:0] arburst,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI RREADY" *)
    output logic rready,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI RVALID" *)
    input logic rvalid,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI RLAST" *)
    input logic rlast,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI RDATA" *)
    input logic [255:0] rdata,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI RRESP" *)
    input logic [1:0] rresp
);
    localparam int WAIT_W = $clog2(PREROLL_CYCLES);
    if (PREROLL_CYCLES < 2 || PRIME_BEATS < 1 || PRIME_BEATS > 512) begin : invalid_config
        initial $fatal(1, "Invalid cam8 playback pre-roll or prime size");
    end

    logic active, streaming;
    logic [WAIT_W-1:0] prime;
    logic [10:0] row;
    logic [9:0] pair_x;
    logic [2:0] fraction;
    logic [8:0] gap;
    logic [63:0] ticks, saved_ticks;
    logic [255:0] head;
    logic [223:0] tail;
    logic [9:0] count;
    logic [8:0] rd, wr;
    (* ram_style = "block" *) logic [255:0] fifo [0:511];

    // 4,147,200 bytes = 8,100 aligned 512-byte bursts. All slots fit inside
    // the 1 GiB aperture and no burst can span a 4 KiB AXI page boundary.
    logic [20:0] burst;
    logic [12:0] remaining;
    logic [3:0] beat;
    typedef enum logic [1:0] {IDLE, OFFER, RECEIVE} bus_t;
    bus_t bus;
    assign araddr = {34'd2,burst,9'b0};
    assign arlen = 8'd15;
    assign arsize = 3'd5;
    assign arburst = 2'b01;
    assign arvalid = bus == OFFER;
    assign rready = bus == RECEIVE;
    assign fault = underflow || protocol_fault;
    assign busy = active || bus != IDLE;
    assign ready = !reset && !busy && !fault;
    wire launch = start && ready;
    wire bad_response = rvalid && (!rready || rresp != 0 || rlast != (&beat));
    wire accept = word_valid && word_ready;
    wire emit_last = accept && word_eol && row == 1079;
    wire begin_line_zero = active && !streaming && prime == 1;
    wire need_head = begin_line_zero || (accept && (&pair_x[2:0]) && !emit_last);
    wire starved = (begin_line_zero && count < 10'(PRIME_BEATS)) || (need_head && count == 0);
    wire stop_now = fault || bad_response || starved;
    wire push = rready && rvalid && !stop_now;
    wire pop = need_head && !stop_now;

    // Reserve space for the entire return before offering a read. Preserve
    // ARVALID and drain through RLAST even when the video deadline is missed.
    always_ff @(posedge clk) begin
        if (reset) begin
            bus <= IDLE;
            remaining <= 0;
            beat <= 0;
            burst <= 0;
            underflow <= 0;
            protocol_fault <= 0;
        end else begin
            if (starved) underflow <= 1;
            if (bad_response) protocol_fault <= 1;
            if (launch) begin
                burst <= 21'(frame_index) * 21'd8100;
                remaining <= 13'd8100;
            end
            case (bus)
                IDLE: if (active && !stop_now && remaining != 0 && count <= 496)
                    bus <= OFFER;
                OFFER: if (arready) begin
                    burst <= burst + 1'b1;
                    remaining <= remaining - 1'b1;
                    beat <= 0;
                    bus <= RECEIVE;
                end
                RECEIVE: if (rvalid) begin
                    beat <= beat + 1'b1;
                    if (rlast) bus <= IDLE;
                end
                default: bus <= IDLE;
            endcase
        end
    end

    // Synchronous block RAM read. Preload the next line of eight words on
    // the edge accepting the last lane of its predecessor.
    always_ff @(posedge clk) begin
        if (push) fifo[wr] <= rdata;
        if (pop) head <= fifo[rd];
        if (reset || launch) begin
            rd <= 0;
            wr <= 0;
            count <= 0;
        end else begin
            if (push) wr <= wr + 1'b1;
            if (pop) rd <= rd + 1'b1;
            count <= count + 10'(push) - 10'(pop);
        end
        if (accept) tail <= pair_x[2:0] == 0 ? head[255:32] : {32'd0,tail[223:32]};
    end

    // Tick offset = floor(row * 18750/7 + pair_x * 5/2). Track the
    // fractional part of each row in sevenths. At the end of a line the
    // next word follows 281 clocks later, or 282 when the residue is 3.
    assign word_valid = !reset && streaming && gap == 0;
    assign word_sof = word_valid && row == 0 && pair_x == 0;
    assign word_eol = word_valid && pair_x == 959;
    assign word_data = pair_x[2:0] == 0 ? head[31:0] : tail[31:0];
    assign word_capture_ticks = saved_ticks;
    always_ff @(posedge clk) begin
        if (reset) begin
            active <= 0;
            streaming <= 0;
            done <= 0;
            ticks <= 0;
            saved_ticks <= 0;
            word_frame_id <= 0;
            prime <= 0;
            row <= 0;
            pair_x <= 0;
            fraction <= 0;
            gap <= 0;
        end else begin
            ticks <= ticks + 1'b1;
            done <= 0;
            if (begin_line_zero) saved_ticks <= ticks + 1'b1;
            if (stop_now) begin
                active <= 0;
                streaming <= 0;
            end else if (launch) begin
                active <= 1;
                prime <= WAIT_W'(PREROLL_CYCLES-1);
                word_frame_id <= word_frame_id + 1'b1;
                row <= 0;
                pair_x <= 0;
                fraction <= 0;
                gap <= 0;
            end else if (active && !streaming) begin
                prime <= prime - 1'b1;
                if (begin_line_zero) streaming <= 1;
            end else if (streaming && (gap != 0 || word_ready)) begin
                if (gap != 0) gap <= gap - 1'b1;
                else if (emit_last) begin
                    done <= 1;
                    active <= 0;
                    streaming <= 0;
                end else if (word_eol) begin
                    row <= row + 1'b1;
                    pair_x <= 0;
                    fraction <= fraction >= 3 ? fraction - 3'd3 : fraction + 3'd4;
                    gap <= fraction == 3 ? 9'd281 : 9'd280;
                end else begin
                    pair_x <= pair_x + 1'b1;
                    gap <= (fraction[2] ^ pair_x[0]) ? 9'd2 : 9'd1;
                end
            end
        end
    end
endmodule
