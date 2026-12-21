// Entropy-only previous-row metadata for one row-aligned native slice.
module avc_uhd_syntax_row_ledger #(
    parameter int MB_COLUMNS = 240,
    parameter int META_BITS = 35,
    parameter int EPOCH_BITS = 8,
    localparam int COLUMN_BITS = MB_COLUMNS > 1 ? $clog2(MB_COLUMNS) : 1
) (
    input logic clk, rst, abort_slice,
    input logic slice_start,
    input logic [EPOCH_BITS-1:0] slice_epoch,
    input logic [15:0] first_mb,

    input logic query_valid,
    output logic query_ready,
    input logic [EPOCH_BITS-1:0] query_epoch,
    input logic [15:0] query_mb,
    output logic response_valid,
    input logic response_ready,
    output logic [EPOCH_BITS-1:0] response_epoch,
    output logic [15:0] response_mb,
    output logic top_available,
    output logic [META_BITS-1:0] top_metadata,

    input logic commit_valid,
    output logic commit_ready,
    input logic [EPOCH_BITS-1:0] commit_epoch,
    input logic [15:0] commit_mb,
    input logic [META_BITS-1:0] commit_metadata,
    input logic commit_last,
    output logic active, protocol_fault
);
    localparam logic [COLUMN_BITS-1:0] LAST_COLUMN = COLUMN_BITS'(MB_COLUMNS - 1);
    logic [META_BITS-1:0] metadata[MB_COLUMNS];
    logic [META_BITS-1:0] previous_row;
    logic [EPOCH_BITS-1:0] live_epoch;
    logic [15:0] cursor;
    logic [COLUMN_BITS-1:0] column;
    logic pending_response, claimed, have_above;

    wire visible = !rst && !abort_slice && !slice_start && active && !protocol_fault;
    wire matched_query = query_valid && query_ready && query_epoch == live_epoch && query_mb == cursor;
    wire matched_commit = commit_valid && commit_ready && commit_epoch == live_epoch && commit_mb == cursor &&
                          (commit_last || !(&cursor));
    assign query_ready = visible && !claimed;
    assign commit_ready = visible && claimed && !pending_response;
    assign response_valid = visible && pending_response;
    assign response_epoch = live_epoch;
    assign response_mb = cursor;
    assign top_available = response_valid && have_above;
    assign top_metadata = top_available ? previous_row : '0;

    // Ordered per-column ownership guarantees the previous row was written
    // in the current epoch. The first row never reads retained RAM contents.
    always_ff @(posedge clk) begin
        if (matched_query && have_above) previous_row <= metadata[column];
        if (matched_commit) metadata[column] <= commit_metadata;
    end

    always_ff @(posedge clk) begin
        if (rst || abort_slice) begin
            active <= 0;
            protocol_fault <= 0;
            pending_response <= 0;
            claimed <= 0;
            have_above <= 0;
            column <= 0;
        end else if (slice_start) begin
            active <= 1;
            protocol_fault <= 0;
            pending_response <= 0;
            claimed <= 0;
            have_above <= 0;
            column <= 0;
            cursor <= first_mb;
            live_epoch <= slice_epoch;
        end else if ((query_valid && query_ready && !matched_query) || (commit_valid && commit_ready && !matched_commit)) begin
            protocol_fault <= 1;
            active <= 0;
            pending_response <= 0;
            claimed <= 0;
        end else begin
            if (matched_query) begin
                pending_response <= 1;
                claimed <= 1;
            end else if (response_valid && response_ready) pending_response <= 0;

            if (matched_commit) begin
                claimed <= 0;
                if (commit_last) active <= 0;
                else begin
                    cursor <= cursor + 1'b1;
                    if (column == LAST_COLUMN) begin
                        column <= 0;
                        have_above <= 1;
                    end else column <= column + 1'b1;
                end
            end
        end
    end
endmodule
