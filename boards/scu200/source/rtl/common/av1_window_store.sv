`timescale 1ns/1ps

// Two local 128x64 windows for a pitched 4:2:0 picture. Plane base addresses
// already include the window origin. Y uses 2048 bytes per row and U/V use
// 1024. Local beats 0..255 are Y, 256..319 are U, and 320..383 are V.
// The caller owns the banks and writes every reconstruction byte before
// requesting its flush. AXI requests and responses use one implicit ID.
module av1_window_store #(
    parameter int ADDR_WIDTH = 64,
    parameter int READ_CREDITS = 4,
    parameter int WRITE_CREDITS = 4,
    localparam int RC_WIDTH = $clog2(READ_CREDITS+1),
    localparam int WC_WIDTH = $clog2(WRITE_CREDITS+1)
) (
    input logic clk, reset,
    input logic fill_valid,
    output logic fill_ready,
    input logic fill_bank, fill_use_reference,
    input logic [2:0][ADDR_WIDTH-1:0] fill_source, fill_reference,
    output logic fill_done_valid,
    input logic fill_done_ready,
    output logic fill_done_bank, fill_error,

    input logic read_valid,
    output logic read_ready,
    input logic read_bank,
    input logic [8:0] read_beat,
    output logic read_response_valid,
    input logic read_response_ready,
    output logic [255:0] read_source_data, read_reference_data,

    input logic recon_valid,
    output logic recon_ready,
    output logic recon_idle,
    input logic recon_bank,
    input logic [8:0] recon_beat,
    input logic [255:0] recon_data,
    input logic [31:0] recon_strb,
    input logic flush_valid,
    output logic flush_ready,
    input logic flush_bank,
    input logic [2:0][ADDR_WIDTH-1:0] flush_destination,
    output logic flush_done_valid,
    input logic flush_done_ready,
    output logic flush_done_bank, flush_error,

    output logic m_axi_arvalid,
    input logic m_axi_arready,
    output logic [ADDR_WIDTH-1:0] m_axi_araddr,
    output logic [7:0] m_axi_arlen,
    output logic [2:0] m_axi_arsize,
    output logic [1:0] m_axi_arburst,
    input logic m_axi_rvalid,
    output logic m_axi_rready,
    input logic [255:0] m_axi_rdata,
    input logic m_axi_rlast,
    input logic [1:0] m_axi_rresp,

    output logic m_axi_awvalid,
    input logic m_axi_awready,
    output logic [ADDR_WIDTH-1:0] m_axi_awaddr,
    output logic [7:0] m_axi_awlen,
    output logic [2:0] m_axi_awsize,
    output logic [1:0] m_axi_awburst,
    output logic m_axi_wvalid,
    input logic m_axi_wready,
    output logic [255:0] m_axi_wdata,
    output logic [31:0] m_axi_wstrb,
    output logic m_axi_wlast,
    input logic m_axi_bvalid,
    output logic m_axi_bready,
    input logic [1:0] m_axi_bresp
);
    typedef logic [2:0][ADDR_WIDTH-1:0] bases_t;

    function automatic logic aligned(input bases_t bases);
        return bases[0][6:0] == 0 && bases[1][5:0] == 0 && bases[2][5:0] == 0;
    endfunction

    // Row numbers 0..63 are Y, 64..95 are U, and 96..127 are V.
    function automatic logic [ADDR_WIDTH-1:0] row_address(input bases_t bases, input logic [6:0] row);
        if (!row[6]) return bases[0] + (ADDR_WIDTH'(row[5:0]) << 11);
        if (!row[5]) return bases[1] + (ADDR_WIDTH'(row[4:0]) << 10);
        return bases[2] + (ADDR_WIDTH'(row[4:0]) << 10);
    endfunction

    function automatic logic [8:0] row_start(input logic [6:0] row);
        return row[6] ? 9'd256 + {2'b0,row[5:0],1'b0} : {1'b0,row[5:0],2'b0};
    endfunction

    logic fill_active, with_reference, issue_complete;
    logic [1:0] bank_valid, bank_reference;
    bases_t source_base, reference_base;
    logic [7:0] issue_row, receive_row;
    logic [2:0] receive_beat;
    logic [RC_WIDTH-1:0] reads_pending;
    wire [7:0] last_fill_row = {with_reference,7'h7f};
    wire [2:0] receive_last_beat = receive_row[6] ? 3'd1 : 3'd3;
    wire [8:0] fill_address = row_start(receive_row[6:0]) + 9'(receive_beat);
    wire start_fill = fill_valid && fill_ready;
    wire issue_read = m_axi_arvalid && m_axi_arready;
    wire receive_data = m_axi_rvalid && m_axi_rready;
    wire retire_read = receive_data && m_axi_rlast;
    wire read_fault = m_axi_rresp != 0 || m_axi_rlast != (receive_beat == receive_last_beat);
    wire fill_write = receive_data && receive_beat <= receive_last_beat;

    assign fill_ready = !reset && !fill_active && !fill_done_valid;
    assign m_axi_arvalid = !reset && fill_active && !issue_complete &&
                           reads_pending < RC_WIDTH'(READ_CREDITS);
    assign m_axi_araddr = row_address(issue_row[7] ? reference_base : source_base, issue_row[6:0]);
    assign m_axi_arlen = issue_row[6] ? 8'd1 : 8'd3;
    assign m_axi_arsize = 3'd5;
    assign m_axi_arburst = 2'b01;
    assign m_axi_rready = !reset && fill_active && reads_pending != 0;

    always_ff @(posedge clk) begin
        if (reset) begin
            fill_active <= 0;
            fill_done_valid <= 0;
            bank_valid <= 0;
            bank_reference <= 0;
            reads_pending <= 0;
        end else begin
            if (fill_done_valid && fill_done_ready) fill_done_valid <= 0;
            case ({issue_read,retire_read})
                2'b10: reads_pending <= reads_pending + 1'b1;
                2'b01: reads_pending <= reads_pending - 1'b1;
                default: ;
            endcase
            if (start_fill) begin
                fill_done_bank <= fill_bank;
                bank_valid[fill_bank] <= 0;
                with_reference <= fill_use_reference;
                source_base <= fill_source;
                reference_base <= fill_reference;
                issue_row <= 0;
                receive_row <= 0;
                receive_beat <= 0;
                issue_complete <= 0;
                if (!aligned(fill_source) || (fill_use_reference && !aligned(fill_reference))) begin
                    fill_done_valid <= 1;
                    fill_error <= 1;
                end else begin
                    fill_active <= 1;
                    fill_error <= 0;
                end
            end
            if (issue_read) begin
                if (issue_row == last_fill_row) issue_complete <= 1;
                else issue_row <= issue_row + 1'b1;
            end
            if (receive_data) begin
                if (read_fault) fill_error <= 1;
                if (retire_read) begin
                    receive_beat <= 0;
                    if (receive_row == last_fill_row) begin
                        fill_done_valid <= 1;
                        fill_active <= 0;
                        bank_valid[fill_done_bank] <= !(fill_error || read_fault);
                        bank_reference[fill_done_bank] <= with_reference;
                    end else receive_row <= receive_row + 1'b1;
                end else if (!(&receive_beat)) receive_beat <= receive_beat + 1'b1;
            end
        end
    end

    logic output_bank, output_has_reference;
    logic [1:0][255:0] source_q, reference_q;
    wire local_read = read_valid && read_ready;
    assign read_ready = !reset && read_beat < 9'd384 && bank_valid[read_bank] &&
                        !(start_fill && fill_bank == read_bank) &&
                        (!read_response_valid || read_response_ready);
    assign read_source_data = source_q[output_bank];
    assign read_reference_data = output_has_reference ? reference_q[output_bank] : '0;
    always_ff @(posedge clk) begin
        if (reset) read_response_valid <= 0;
        else if (local_read || read_response_ready) read_response_valid <= local_read;
        if (local_read) begin
            output_bank <= read_bank;
            output_has_reference <= bank_reference[read_bank];
        end
    end

    typedef enum logic [2:0] {WRITE_IDLE, WRITE_ADDRESS, WRITE_PREFETCH, WRITE_DATA, WRITE_DRAIN} write_state_t;
    write_state_t write_state;
    bases_t destination_base;
    logic [6:0] write_row;
    logic [1:0] write_beat;
    logic [WC_WIDTH-1:0] writes_pending;
    logic [1:0][255:0] reconstruction_q;
    logic recon_pending, pending_bank;
    logic [8:0] pending_beat;
    logic [255:0] pending_data;
    logic [31:0] pending_strb;
    wire issue_write = m_axi_awvalid && m_axi_awready;
    wire send_write_data = m_axi_wvalid && m_axi_wready;
    wire retire_write = m_axi_bvalid && m_axi_bready;
    wire schedule_flush = !reset && write_state == WRITE_IDLE && !flush_done_valid;
    wire start_flush = flush_valid && flush_ready;
    wire pending_conflicts = recon_pending && pending_bank == flush_bank;
    wire local_recon = recon_valid && recon_ready;
    wire read_reconstruction = write_state == WRITE_PREFETCH || (send_write_data && !m_axi_wlast);
    wire [8:0] reconstruction_address = row_start(write_row) +
        (write_state == WRITE_PREFETCH ? 9'd0 : 9'(write_beat) + 9'd1);

    assign flush_ready = schedule_flush && !pending_conflicts;
    assign recon_idle = !recon_pending;
    assign recon_ready = !reset && recon_beat < 9'd384 &&
                         !((write_state != WRITE_IDLE && recon_bank == flush_done_bank) ||
                           (schedule_flush && flush_valid && recon_bank == flush_bank));
    assign m_axi_awvalid = !reset && write_state == WRITE_ADDRESS &&
                           writes_pending < WC_WIDTH'(WRITE_CREDITS);
    assign m_axi_awaddr = row_address(destination_base, write_row);
    assign m_axi_awlen = write_row[6] ? 8'd1 : 8'd3;
    assign m_axi_awsize = 3'd5;
    assign m_axi_awburst = 2'b01;
    assign m_axi_wvalid = !reset && write_state == WRITE_DATA;
    assign m_axi_wdata = reconstruction_q[flush_done_bank];
    assign m_axi_wstrb = '1;
    assign m_axi_wlast = write_beat == (write_row[6] ? 2'd1 : 2'd3);
    assign m_axi_bready = !reset && writes_pending != 0;

    // The BRAM write consumes a previously accepted transaction. A flush
    // for that bank waits for the last accepted word to reach the array.
    always_ff @(posedge clk) begin
        recon_pending <= local_recon;
        if (local_recon) begin
            pending_bank <= recon_bank;
            pending_beat <= recon_beat;
            pending_data <= recon_data;
            pending_strb <= recon_strb;
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            write_state <= WRITE_IDLE;
            flush_done_valid <= 0;
            writes_pending <= 0;
        end else begin
            if (flush_done_valid && flush_done_ready) flush_done_valid <= 0;
            case ({issue_write,retire_write})
                2'b10: writes_pending <= writes_pending + 1'b1;
                2'b01: writes_pending <= writes_pending - 1'b1;
                default: ;
            endcase
            if (retire_write && m_axi_bresp != 0) flush_error <= 1;
            case (write_state)
                WRITE_IDLE: if (start_flush) begin
                    flush_done_bank <= flush_bank;
                    destination_base <= flush_destination;
                    write_row <= 0;
                    flush_error <= !aligned(flush_destination);
                    if (!aligned(flush_destination)) flush_done_valid <= 1;
                    else write_state <= WRITE_ADDRESS;
                end
                WRITE_ADDRESS: if (issue_write) write_state <= WRITE_PREFETCH;
                WRITE_PREFETCH: begin
                    write_beat <= 0;
                    write_state <= WRITE_DATA;
                end
                WRITE_DATA: if (send_write_data) begin
                    if (!m_axi_wlast) write_beat <= write_beat + 1'b1;
                    else if (&write_row) write_state <= WRITE_DRAIN;
                    else begin
                        write_row <= write_row + 1'b1;
                        write_state <= WRITE_ADDRESS;
                    end
                end
                WRITE_DRAIN: if (writes_pending == 0) begin
                    flush_done_valid <= 1;
                    write_state <= WRITE_IDLE;
                end
                default: write_state <= WRITE_IDLE;
            endcase
        end
    end

    for (genvar bank = 0; bank < 2; bank++) begin : windows
        for (genvar lane = 0; lane < 4; lane++) begin : banks
            (* ram_style = "block" *) logic [63:0] source [0:383];
            (* ram_style = "block" *) logic [63:0] reference [0:383];
            (* ram_style = "block" *) logic [63:0] reconstruction [0:383];
            always_ff @(posedge clk) begin
                if (fill_write && fill_done_bank == 1'(bank)) begin
                    if (!receive_row[7]) source[fill_address] <= m_axi_rdata[64*lane+:64];
                    else reference[fill_address] <= m_axi_rdata[64*lane+:64];
                end
                if (local_read && read_bank == 1'(bank)) begin
                    source_q[bank][64*lane+:64] <= source[read_beat];
                    reference_q[bank][64*lane+:64] <= reference[read_beat];
                end
                if (!reset && recon_pending && pending_bank == 1'(bank))
                    for (int b = 0; b < 8; b++)
                        if (pending_strb[8*lane+b])
                            reconstruction[pending_beat][8*b+:8] <= pending_data[64*lane+8*b+:8];
                if (read_reconstruction && flush_done_bank == 1'(bank))
                    reconstruction_q[bank][64*lane+:64] <= reconstruction[reconstruction_address];
            end
        end
    end
endmodule
