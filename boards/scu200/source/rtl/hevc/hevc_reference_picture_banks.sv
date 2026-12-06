`timescale 1ns/1ps

// Keeps the hevc_picture_banks reserve, commit and raster interfaces. A
// display entry and the committed reference each own their own bank hold.
module hevc_reference_picture_banks #(
    parameter int DISPLAY_DEPTH = 4,
    parameter int EPOCH_BITS = 16
) (
    input logic clk, reset,
    input logic reserve_valid,
    output logic reserve_ready,
    output logic decode_bank, decode_allocated,

    input logic commit_valid, commit_supported,
    output logic commit_ready,
    input logic alias_valid, alias_supported,
    input logic [EPOCH_BITS-1:0] alias_epoch,
    output logic alias_ready,
    output logic reference_valid, reference_bank,
    output logic [EPOCH_BITS-1:0] reference_epoch,

    output logic info_valid, info_supported,
    input logic info_ready,
    output logic drain_active, drain_bank,
    input logic drain_done
);
    localparam int INDEX_BITS = DISPLAY_DEPTH > 1 ? $clog2(DISPLAY_DEPTH) : 1;
    localparam int COUNT_BITS = $clog2(DISPLAY_DEPTH+1);

    typedef struct packed {
        logic supported;
        logic bank;
    } entry_t;

    entry_t display_queue [0:DISPLAY_DEPTH-1];
    logic [INDEX_BITS-1:0] head, tail;
    logic [COUNT_BITS-1:0] count;
    logic [COUNT_BITS-1:0] display_holds [0:1];
    logic [1:0] available;
    logic draining;

    wire retire = (info_valid && info_ready && !info_supported) || (drain_active && drain_done);
    wire have_slot = count < COUNT_BITS'(DISPLAY_DEPTH) || retire;
    wire commit = commit_valid && commit_ready;
    wire alias_commit = alias_valid && alias_ready;
    wire push = commit || alias_commit;
    wire commit_reference = commit && commit_supported && decode_allocated;
    wire alias_reference = alias_commit && alias_supported && reference_valid &&
                           alias_epoch == reference_epoch;
    wire selected_bank = commit ? decode_bank : reference_bank;
    wire selected_supported = commit_reference || alias_reference;

    assign reserve_ready = !reset && !decode_allocated && |available;
    assign commit_ready = !reset && have_slot;
    // Serialize the two result sources in the existing in-order display FIFO.
    // A held alias names the epoch observed by the decoder, so replacement
    // cannot silently turn that pending alias into a read of a newer picture.
    assign alias_ready = !reset && have_slot && !commit_valid;
    assign info_valid = !reset && count != 0 && !draining;
    assign info_supported = display_queue[head].supported;
    assign drain_active = !reset && draining;
    assign drain_bank = display_queue[head].bank;

    function automatic logic [INDEX_BITS-1:0] advance(input logic [INDEX_BITS-1:0] index);
        return index == INDEX_BITS'(DISPLAY_DEPTH-1) ? '0 : index + 1'b1;
    endfunction

    for (genvar bank = 0; bank < 2; bank++) begin : holds
        wire added = push && selected_supported && selected_bank == 1'(bank);
        wire removed = retire && draining && drain_bank == 1'(bank);
        assign available[bank] = display_holds[bank] == 0 &&
                                 (!reference_valid || reference_bank != 1'(bank));
        always_ff @(posedge clk) begin
            if (reset)
                display_holds[bank] <= 0;
            else case ({added, removed})
                2'b10: display_holds[bank] <= display_holds[bank] + 1'b1;
                2'b01: display_holds[bank] <= display_holds[bank] - 1'b1;
                default: ;
            endcase
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            decode_allocated <= 0;
            decode_bank <= 0;
            reference_valid <= 0;
            reference_bank <= 0;
            reference_epoch <= 0;
            draining <= 0;
            head <= 0;
            tail <= 0;
            count <= 0;
        end else begin
            if (info_valid && info_ready && info_supported)
                draining <= 1;
            if (retire) begin
                draining <= 0;
                head <= advance(head);
            end

            if (commit)
                decode_allocated <= 0;
            if (reserve_valid && reserve_ready) begin
                decode_bank <= !available[0];
                decode_allocated <= 1;
            end
            if (commit_reference) begin
                reference_valid <= 1;
                reference_bank <= decode_bank;
                reference_epoch <= reference_epoch + 1'b1;
            end

            if (push) begin
                display_queue[tail] <= {selected_supported, selected_bank};
                tail <= advance(tail);
            end
            case ({push, retire})
                2'b10: count <= count + 1'b1;
                2'b01: count <= count - 1'b1;
                default: ;
            endcase
        end
    end
endmodule
