`timescale 1ns/1ps
// In-order status and raster retirement for two separately owned pictures.
// The active raster holds its queue entry until its last accepted word.
module hevc_picture_banks (
    input logic clk, reset,
    input logic reserve_valid,
    output logic reserve_ready,
    output logic decode_bank, decode_allocated,
    input logic commit_valid,
    output logic commit_ready,
    input logic commit_supported,
    output logic info_valid,
    input logic info_ready,
    output logic info_supported,
    output logic drain_active, drain_bank,
    input logic drain_done
);
    logic [1:0] bank_busy, accepted, committed_bank;
    logic [1:0] count;
    logic put_index, take_index;
    logic starting, retiring, committing, reserving, commit_picture;

    assign reserve_ready = !reset && !decode_allocated && bank_busy != 2'b11;
    assign reserving = reserve_valid && reserve_ready;
    assign info_valid = !reset && count != 0 && !drain_active;
    assign info_supported = accepted[take_index];
    assign drain_bank = committed_bank[take_index];
    assign starting = info_valid && info_ready && info_supported;
    assign retiring = (info_valid && info_ready && !info_supported) || (drain_active && drain_done);
    assign commit_ready = !reset && (count < 2 || retiring);
    assign committing = commit_valid && commit_ready;
    assign commit_picture = commit_supported && decode_allocated;

    always_ff @(posedge clk) begin
        if (reset) begin
            bank_busy <= 0;
            decode_allocated <= 0;
            drain_active <= 0;
            put_index <= 0;
            take_index <= 0;
            count <= 0;
        end else begin
            if (starting)
                drain_active <= 1;
            if (retiring) begin
                if (drain_active) begin
                    drain_active <= 0;
                    bank_busy[drain_bank] <= 0;
                end
                take_index <= !take_index;
            end

            if (committing) begin
                accepted[put_index] <= commit_picture;
                committed_bank[put_index] <= decode_bank;
                put_index <= !put_index;
                if (decode_allocated && !commit_picture)
                    bank_busy[decode_bank] <= 0;
                decode_allocated <= 0;
            end

            if (reserving) begin
                // Bank 0 is preferred when both banks are free.
                decode_bank <= bank_busy[0];
                bank_busy[bank_busy[0]] <= 1;
                decode_allocated <= 1;
            end

            case ({committing,retiring})
                2'b10: count <= count + 1'b1;
                2'b01: count <= count - 1'b1;
                default: ;
            endcase
        end
    end
endmodule
