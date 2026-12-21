// Bind the one pending syntax owner to the independently retired pixel row.
module avc_uhd_header_lookahead_join #(
    parameter int EPOCH_BITS = 8
) (
    input logic clk, flush,
    input logic [EPOCH_BITS-1:0] epoch,
    input logic syntax_claim,
    input logic [15:0] syntax_address,
    input logic [15:0] pixel_cursor,
    output logic pixel_request_valid,
    input logic pixel_request_ready,
    input logic pixel_response_valid,
    output logic pixel_response_ready,
    input logic header_valid,
    input logic [15:0] header_address,
    input logic old_queue_empty, reconstruction_ready,
    output logic header_ready, reconstruction_header_valid,
    output logic claim_pending, pixel_granted,
    output logic [15:0] claimed_address,
    output logic protocol_fault
);
    logic requested;
    logic [EPOCH_BITS-1:0] claim_epoch;
    wire live = !flush && !protocol_fault;
    wire tag_valid = claim_epoch == epoch && claimed_address == pixel_cursor;
    wire header_grant = live && claim_pending && pixel_granted && tag_valid && header_address == claimed_address && old_queue_empty;

    assign pixel_request_valid = live && claim_pending && !requested && !pixel_granted;
    assign pixel_response_ready = live && claim_pending && requested && !pixel_granted;
    assign reconstruction_header_valid = header_grant && header_valid;
    assign header_ready = header_grant && reconstruction_ready;

    always_ff @(posedge clk) begin
        if (flush) begin
            claim_pending <= 0;
            requested <= 0;
            pixel_granted <= 0;
            protocol_fault <= 0;
        end else begin
            if (syntax_claim && live) begin
                if (claim_pending) protocol_fault <= 1;
                else begin
                    claim_pending <= 1;
                    claim_epoch <= epoch;
                    claimed_address <= syntax_address;
                end
            end
            if (pixel_request_valid && pixel_request_ready) begin
                if (!tag_valid) protocol_fault <= 1;
                else requested <= 1;
            end
            if (pixel_response_valid && pixel_response_ready) begin
                if (!tag_valid) protocol_fault <= 1;
                else pixel_granted <= 1;
            end
            if (live && header_valid && (!claim_pending || claim_epoch != epoch || header_address != claimed_address))
                protocol_fault <= 1;
            if (header_valid && header_ready) begin
                claim_pending <= 0;
                requested <= 0;
                pixel_granted <= 0;
            end
        end
    end
endmodule
