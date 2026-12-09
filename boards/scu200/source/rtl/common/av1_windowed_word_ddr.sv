`timescale 1ns/1ps

// Retain one 128x64 region per tile for the fixed encoder. The pitched word
// store handles the initial source capture.
module av1_windowed_word_ddr #(
    parameter bit PACKED_ROWS = 0,
    parameter bit ISSUE_ON_HIT = 1,
    parameter bit FORWARD_RESPONSE = 1,
    parameter bit EXTERNAL_SOURCE = 0
) (
    input logic clk, reset, soft_reset,
    output logic soft_reset_done,
    input logic write_valid, write_flush, read_invalidate, frame_done,
    output logic write_ready, write_idle, memory_error,
    input logic [63:0] write_address, read_address,
    input logic [31:0] write_word,
    input logic read_valid, response_ready,
    output logic read_ready, response_valid, response_error,
    output logic [31:0] response_word,
    output logic [127:0] response_source_pixels, response_reference_pixels,
    input logic [63:0] source_base, reference_base, reconstruction_base,
    input logic reference_valid,
    output logic arvalid, awvalid, wvalid, wlast, rready, bready,
    input logic arready, awready, wready, rvalid, rlast, bvalid,
    output logic [63:0] araddr, awaddr,
    output logic [7:0] arlen, awlen,
    input logic [255:0] rdata,
    output logic [255:0] wdata,
    output logic [31:0] wstrb,
    input logic [1:0] rresp, bresp
);
    localparam int Y_PITCH = 2048, C_PITCH = 1024;
    localparam int Y_BYTES = Y_PITCH * 1088, C_BYTES = C_PITCH * 544;
    localparam int TILE_SPLIT = 1024;

    typedef struct packed {
        logic bank;
        logic [8:0] region;
        logic [8:0] beat;
        logic [2:0] lane;
    } word_position_t;

    function automatic word_position_t position(input logic [21:0] offset);
        word_position_t result;
        logic [21:0] component;
        logic [10:0] x, y;
        if (offset < 22'(Y_BYTES)) begin
            x = offset[10:0];
            y = 11'(offset >> 11);
            result.beat = {1'b0, y[5:0], x[6:5]};
            result.lane = x[4:2];
        end else begin
            component = offset - (offset >= 22'(Y_BYTES+C_BYTES) ? 22'(Y_BYTES+C_BYTES) : 22'(Y_BYTES));
            x = {component[9:0], 1'b0};
            y = {component[19:10], 1'b0};
            result.beat = {2'b10, offset >= 22'(Y_BYTES+C_BYTES), y[5:1], x[6]};
            result.lane = x[5:3];
        end
        result.bank = x >= 11'(TILE_SPLIT);
        result.region = {y[10:6], x[10:7]};
        return result;
    endfunction

    function automatic logic [2:0][63:0] plane_addresses(
        input logic [63:0] base, input logic [8:0] region
    );
        logic [63:0] y_offset, c_offset;
        y_offset = (64'(region[8:4]) << 17) | (64'(region[3:0]) << 7);
        c_offset = (64'(region[8:4]) << 15) | (64'(region[3:0]) << 6);
        return {base + 64'(Y_BYTES+C_BYTES) + c_offset,
                base + 64'(Y_BYTES) + c_offset,
                base + y_offset};
    endfunction

    typedef enum logic [3:0] { IDLE, SELECT, EVICT, EVICT_WAIT, FILL, FILL_WAIT,
                              READ_WORD, READ_WAIT, RESPOND, FLUSH, FLUSH_WAIT } state_t;
    state_t state;
    logic codec_epoch, aborting, window_error;
    logic [1:0] resident, dirty;
    logic [8:0] window_region [2];
    logic [63:0] demand_address;
    logic demand_reference;
    word_position_t demand, recon;
    logic flushing_bank;
    logic [31:0] saved_word;
    logic [127:0] saved_source_pixels, saved_reference_pixels;
    logic saved_error;
    wire abort_request = soft_reset || aborting;
    wire source_word = read_address[63:22] == source_base[63:22];
    wire reference_word = reference_valid && read_address[63:22] == reference_base[63:22];
    wire source_address_valid = source_word || reference_word;

    wire capture_done, capture_ready, capture_idle, capture_error;
    wire capture_awvalid, capture_wvalid, capture_wlast, capture_bready;
    wire [63:0] capture_awaddr;
    wire [7:0] capture_awlen;
    wire [255:0] capture_wdata;
    wire [31:0] capture_wstrb;
    if (EXTERNAL_SOURCE) begin : no_capture
        assign capture_done = soft_reset;
        assign capture_idle = 1;
        assign {capture_ready, capture_error, capture_awvalid, capture_wvalid, capture_wlast,
                capture_bready, capture_awaddr, capture_awlen, capture_wdata, capture_wstrb} = '0;
    end else begin : local_capture
        pitched_word_ddr #(.WRITE_GATHER_LINES(4), .READ_BURST_BEATS(4)) capture (
            .clk, .reset, .soft_reset, .soft_reset_done(capture_done),
            .write_valid(write_valid && !codec_epoch), .write_flush(write_flush && !codec_epoch),
            .write_ready(capture_ready), .write_idle(capture_idle), .write_error(capture_error),
            .write_address, .write_word,
            .read_valid(1'b0), .read_invalidate(1'b0), .read_ready(), .read_address(64'd0),
            .response_valid(), .response_ready(1'b0), .response_word(), .response_error(),
            .arvalid(), .arready(1'b0), .araddr(), .arlen(), .rvalid(1'b0), .rready(),
            .rdata(256'd0), .rresp(2'd0), .rlast(1'b0),
            .awvalid(capture_awvalid), .awready(awready && !codec_epoch), .awaddr(capture_awaddr),
            .awlen(capture_awlen), .wvalid(capture_wvalid), .wready(wready && !codec_epoch),
            .wdata(capture_wdata), .wstrb(capture_wstrb), .wlast(capture_wlast),
            .bvalid(bvalid && !codec_epoch), .bready(capture_bready), .bresp
        );
    end

    wire fill_ready, fill_done_valid, fill_error, local_ready, local_response_valid, recon_ready;
    wire window_recon_idle;
    wire flush_ready, flush_done_valid, flush_error;
    wire [255:0] local_source, local_reference;
    wire window_awvalid, window_wvalid, window_wlast, window_bready;
    wire [63:0] window_awaddr;
    wire [7:0] window_awlen;
    wire [255:0] window_wdata;
    wire [31:0] window_wstrb;
    wire window_flush_bank = state == EVICT ? demand.bank : flushing_bank;
    wire window_recon_valid = write_address[63:22] == reconstruction_base[63:22] &&
                              resident[recon.bank] && window_region[recon.bank] == recon.region;
    wire local_write = codec_epoch && write_valid && !abort_request && !write_flush;
    wire resident_hit = resident[demand.bank] && window_region[demand.bank] == demand.region;
    wire local_read = !abort_request && (state == READ_WORD ||
                      (ISSUE_ON_HIT && state == SELECT && !saved_error && resident_hit));
    wire local_consume = state == READ_WAIT &&
                         (!FORWARD_RESPONSE || abort_request || response_ready);
    wire [255:0] local_word = demand_reference ? local_reference : local_source;
    wire [31:0] word_slice = local_word[32*demand.lane+:32];
    wire [127:0] source_slice = 128'(local_source >> {demand.lane[2:1], 6'b0});
    wire [127:0] reference_slice = 128'(local_reference >> {demand.lane[2:1], 6'b0});
    assign demand = position(demand_address[21:0]);
    assign recon = position(write_address[21:0]);

    av1_window_store windows (
        .clk, .reset,
        .fill_valid(state == FILL && !abort_request), .fill_ready, .fill_bank(demand.bank),
        .fill_use_reference(reference_valid),
        .fill_source(plane_addresses(source_base, demand.region)),
        .fill_reference(plane_addresses(reference_base, demand.region)),
        .fill_done_valid, .fill_done_ready(state == FILL_WAIT), .fill_done_bank(), .fill_error,
        .read_valid(local_read), .read_ready(local_ready),
        .read_bank(demand.bank), .read_beat(demand.beat), .read_response_valid(local_response_valid),
        .read_response_ready(local_consume), .read_source_data(local_source),
        .read_reference_data(local_reference),
        .recon_valid(local_write && window_recon_valid), .recon_ready, .recon_idle(window_recon_idle),
        .recon_bank(recon.bank),
        .recon_beat(recon.beat), .recon_data({8{write_word}}),
        .recon_strb(32'hf << {recon.lane,2'b00}),
        .flush_valid((state == EVICT || state == FLUSH) && !abort_request), .flush_ready,
        .flush_bank(window_flush_bank),
        .flush_destination(plane_addresses(reconstruction_base, window_region[window_flush_bank])),
        .flush_done_valid, .flush_done_ready(state == EVICT_WAIT || state == FLUSH_WAIT),
        .flush_done_bank(), .flush_error,
        .m_axi_arvalid(arvalid), .m_axi_arready(arready), .m_axi_araddr(araddr),
        .m_axi_arlen(arlen), .m_axi_arsize(), .m_axi_arburst(), .m_axi_rvalid(rvalid),
        .m_axi_rready(rready), .m_axi_rdata(rdata), .m_axi_rlast(rlast), .m_axi_rresp(rresp),
        .m_axi_awvalid(window_awvalid), .m_axi_awready(awready && codec_epoch),
        .m_axi_awaddr(window_awaddr), .m_axi_awlen(window_awlen), .m_axi_awsize(), .m_axi_awburst(),
        .m_axi_wvalid(window_wvalid), .m_axi_wready(wready && codec_epoch), .m_axi_wdata(window_wdata),
        .m_axi_wstrb(window_wstrb), .m_axi_wlast(window_wlast),
        .m_axi_bvalid(bvalid && codec_epoch), .m_axi_bready(window_bready), .m_axi_bresp(bresp)
    );

    assign {awvalid, awaddr, awlen, wvalid, wdata, wstrb, wlast, bready} = codec_epoch ?
        {window_awvalid, window_awaddr, window_awlen, window_wvalid,
         window_wdata, window_wstrb, window_wlast, window_bready} :
        {capture_awvalid, capture_awaddr, capture_awlen, capture_wvalid,
         capture_wdata, capture_wstrb, capture_wlast, capture_bready};
    assign read_ready = codec_epoch && state == IDLE && !abort_request && !write_flush;
    wire forward_local = FORWARD_RESPONSE && state == READ_WAIT && local_response_valid;
    assign response_valid = codec_epoch && (state == RESPOND || forward_local) && !abort_request;
    assign response_word = forward_local && !PACKED_ROWS ? word_slice : saved_word;
    assign response_source_pixels = FORWARD_RESPONSE ? source_slice : saved_source_pixels;
    assign response_reference_pixels = FORWARD_RESPONSE ? reference_slice : saved_reference_pixels;
    assign response_error = saved_error;
    assign write_ready = codec_epoch ? local_write && (!window_recon_valid || recon_ready) : capture_ready;
    assign write_idle = window_recon_idle && (codec_epoch ? state == IDLE && dirty == 0 : capture_idle);
    assign memory_error = capture_error || window_error;
    assign soft_reset_done = capture_done && window_recon_idle && (!codec_epoch || state == IDLE);

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            resident <= 0;
            dirty <= 0;
            codec_epoch <= 0;
            aborting <= 0;
            window_error <= 0;
        end else begin
            if (soft_reset) aborting <= 1;
            if (read_invalidate) codec_epoch <= 1;
            if (frame_done || (abort_request && state == IDLE && !soft_reset)) begin
                resident <= 0;
                dirty <= 0;
                codec_epoch <= 0;
                aborting <= 0;
                window_error <= 0;
            end
            if (local_write && write_ready) begin
                if (window_recon_valid) dirty[recon.bank] <= 1;
                else window_error <= 1;
            end
            case (state)
                IDLE: if (!abort_request && codec_epoch) begin
                    if (write_flush && dirty != 0) begin
                        flushing_bank <= !dirty[0];
                        state <= FLUSH;
                    end else if (read_valid && read_ready) begin
                        demand_address <= read_address;
                        demand_reference <= reference_word;
                        saved_error <= !source_address_valid || read_address[1:0] != 0 ||
                                       (PACKED_ROWS && (!source_word || read_address[2:0] != 0));
                        saved_word <= 0;
                        state <= SELECT;
                    end
                end
                SELECT: if (abort_request) state <= IDLE;
                        else if (saved_error) state <= RESPOND;
                        else if (resident_hit)
                            state <= ISSUE_ON_HIT && local_ready ? READ_WAIT : READ_WORD;
                        else if (dirty[demand.bank]) state <= EVICT;
                        else state <= FILL;
                EVICT: if (abort_request) state <= IDLE;
                       else if (flush_ready) state <= EVICT_WAIT;
                EVICT_WAIT: if (flush_done_valid) begin
                    dirty[demand.bank] <= 0;
                    if (flush_error) begin
                        window_error <= 1;
                        saved_error <= 1;
                    end
                    if (abort_request) state <= IDLE;
                    else state <= flush_error ? RESPOND : FILL;
                end
                FILL: if (abort_request) state <= IDLE;
                      else if (fill_ready) state <= FILL_WAIT;
                FILL_WAIT: if (fill_done_valid) begin
                    resident[demand.bank] <= !fill_error;
                    window_region[demand.bank] <= demand.region;
                    saved_error <= fill_error;
                    if (abort_request) state <= IDLE;
                    else state <= fill_error ? RESPOND : READ_WORD;
                end
                READ_WORD: if (abort_request) state <= IDLE;
                           else if (local_ready) state <= READ_WAIT;
                READ_WAIT: if (local_response_valid && local_consume) begin
                    if (!FORWARD_RESPONSE) begin
                        if (PACKED_ROWS) begin
                            saved_source_pixels <= source_slice;
                            saved_reference_pixels <= reference_slice;
                        end else saved_word <= word_slice;
                    end
                    state <= abort_request || FORWARD_RESPONSE ? IDLE : RESPOND;
                end
                RESPOND: if (abort_request || response_ready) state <= IDLE;
                FLUSH: if (abort_request) state <= IDLE;
                       else if (flush_ready) state <= FLUSH_WAIT;
                FLUSH_WAIT: if (flush_done_valid) begin
                    dirty[flushing_bank] <= 0;
                    if (flush_error) window_error <= 1;
                    state <= IDLE;
                end
                default: state <= IDLE;
            endcase
        end
    end
endmodule
