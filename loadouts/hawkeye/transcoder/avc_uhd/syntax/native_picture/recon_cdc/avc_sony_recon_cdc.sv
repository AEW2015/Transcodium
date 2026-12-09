`timescale 1ns/1ps

// Experimental crossing for ordered reconstruction admission and chroma blocks.
// A producer seals each epoch with DRAIN and waits for its receipt. The sink
// declares quiescence only after its local work and associated faults are final.
module avc_sony_recon_cdc #(
    parameter int DEPTH = 16
) (
    input  logic reset_n, entropy_clk, recon_clk,
    input  logic in_valid,
    output logic in_ready,
    input  logic [1:0] in_kind,
    input  logic [7:0] in_epoch,
    input  logic [15:0] in_address,
    input  logic in_i8, in_last,
    input  logic [4:0] in_index,
    input  logic [255:0] in_levels,
    output logic done_valid,
    input  logic done_ready,
    output logic [7:0] done_epoch,
    output logic [15:0] done_address,
    output logic done_error,
    output logic begin_valid,
    input  logic begin_ready,
    output logic coeff_valid,
    input  logic coeff_ready,
    output logic [7:0] recon_epoch,
    output logic [15:0] recon_address,
    output logic recon_i8, recon_last,
    output logic [4:0] recon_index,
    output logic [255:0] recon_levels,
    input  logic recon_idle, recon_fault,
    output logic recon_failed
);
    localparam logic [1:0] BEGIN_MB = 0, COEFF = 1, DRAIN = 2;
    localparam int REQUEST_WIDTH = 2 + 8 + 16 + 1 + 1 + 5 + 256;
    (* ASYNC_REG="TRUE", preserve, dont_retime *) logic [1:0] entropy_release, recon_release;
    wire entropy_reset_n = entropy_release[1];
    wire recon_reset_n = recon_release[1];

    always_ff @(posedge entropy_clk or negedge reset_n)
        if (!reset_n) entropy_release <= 0;
        else entropy_release <= {entropy_release[0], 1'b1};
    always_ff @(posedge recon_clk or negedge reset_n)
        if (!reset_n) recon_release <= 0;
        else recon_release <= {recon_release[0], 1'b1};

    logic sealed, request_ready, request_valid, read_ready;
    logic [1:0] read_kind;
    wire read_fire = request_valid && read_ready;

    assign in_ready = !sealed && request_ready;
    always_ff @(posedge entropy_clk or negedge entropy_reset_n)
        if (!entropy_reset_n) sealed <= 1'b0;
        else if (done_valid && done_ready) sealed <= 1'b0;
        else if (in_valid && in_ready && in_kind == DRAIN) sealed <= 1'b1;

    native_stream_async_fifo #(.WIDTH(REQUEST_WIDTH), .DEPTH(DEPTH)) requests (
        .w_clk(entropy_clk), .w_reset_n(entropy_reset_n), .w_valid(in_valid && !sealed),
        .w_ready(request_ready), .w_data({in_kind, in_epoch, in_address, in_i8, in_last, in_index, in_levels}),
        .w_credits(), .w_all_returned(),
        .r_clk(recon_clk), .r_reset_n(recon_reset_n), .r_valid(request_valid), .r_ready(read_ready),
        .r_data({read_kind, recon_epoch, recon_address, recon_i8, recon_last, recon_index, recon_levels}),
        .r_available()
    );

    logic epoch_open, seen_epoch, owner_valid, owner_i8, sticky_fault;
    logic [7:0] active_epoch;
    logic [15:0] owner_address;
    wire matching_epoch = epoch_open && recon_epoch == active_epoch;
    wire legal_begin = epoch_open ? !owner_valid && matching_epoch && recon_address == owner_address + 16'd1 :
                                    !seen_epoch || recon_epoch == active_epoch + 8'd1;
    wire legal_coeff = owner_valid && matching_epoch && recon_address == owner_address && recon_i8 == owner_i8;
    wire legal_drain = matching_epoch && !owner_valid && recon_address == owner_address;
    logic receipt_ready;
    wire drain_request = request_valid && read_kind == DRAIN;
    wire read_fault = sticky_fault || (epoch_open && recon_fault);

    assign begin_valid = request_valid && read_kind == BEGIN_MB && legal_begin;
    assign coeff_valid = request_valid && read_kind == COEFF && legal_coeff;
    assign recon_failed = read_fault;

    always_comb begin
        case (read_kind)
            BEGIN_MB: read_ready = !legal_begin || begin_ready;
            COEFF:    read_ready = !legal_coeff || coeff_ready;
            DRAIN:    read_ready = recon_idle && receipt_ready;
            default:  read_ready = 1'b1;
        endcase
    end

    // Keep a presented legal block stable across local error and backpressure.
    // The sticky error invalidates the epoch's eventual receipt, even as the
    // sink drains already submitted work.
    always_ff @(posedge recon_clk or negedge recon_reset_n) begin
        if (!recon_reset_n) begin
            epoch_open <= 1'b0;
            seen_epoch <= 1'b0;
            owner_valid <= 1'b0;
            owner_i8 <= 1'b0;
            active_epoch <= 0;
            owner_address <= 0;
            sticky_fault <= 1'b0;
        end else begin
            if (epoch_open && recon_fault) sticky_fault <= 1'b1;
            if (read_fire) begin
                case (read_kind)
                    BEGIN_MB: if (legal_begin) begin
                        epoch_open <= 1'b1;
                        seen_epoch <= 1'b1;
                        owner_valid <= 1'b1;
                        owner_i8 <= recon_i8;
                        active_epoch <= recon_epoch;
                        owner_address <= recon_address;
                        if (recon_fault) sticky_fault <= 1'b1;
                    end else sticky_fault <= 1'b1;
                    COEFF: if (legal_coeff) begin
                        if (recon_last) owner_valid <= 1'b0;
                    end else sticky_fault <= 1'b1;
                    DRAIN: begin
                        epoch_open <= 1'b0;
                        owner_valid <= 1'b0;
                        sticky_fault <= 1'b0;
                    end
                    default: sticky_fault <= 1'b1;
                endcase
            end
        end
    end

    // Commit only on the slow-domain quiescence edge. Keeping a synthesized
    // event out of the FIFO until it has space lets a concurrent local fault
    // invalidate that commit without altering any previously queued receipt.
    native_stream_async_fifo #(.WIDTH(25), .DEPTH(2)) receipts (
        .w_clk(recon_clk), .w_reset_n(recon_reset_n), .w_valid(drain_request && read_ready),
        .w_ready(receipt_ready),
        .w_data({epoch_open ? active_epoch : recon_epoch, epoch_open ? owner_address : recon_address,
                 read_fault || !legal_drain}),
        .w_credits(), .w_all_returned(),
        .r_clk(entropy_clk), .r_reset_n(entropy_reset_n), .r_valid(done_valid), .r_ready(done_ready),
        .r_data({done_epoch, done_address, done_error}), .r_available()
    );
endmodule
