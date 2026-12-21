// Private Bank A address contract. The legacy codec has its own unchanged map.
module p4_codec_slot_map #(
    parameter logic [63:0] BANK_BASE = 0,
    parameter logic [63:0] PACKET2 = 64'h02000000,
    parameter logic [63:0] SCRATCH2 = 64'h02400000,
    parameter logic [63:0] OUTPUT2 = 64'h01a00000
) (
    input logic [1:0] slot,
    output logic valid,
    output logic [63:0] packet, scratch_y, scratch_uv, encoded
);
    localparam logic [63:0] PACKET_SIZE = 64'h003fff80;
    // Reserve whole windows for the two existing HD scratch leases and for slot 2.
    localparam logic [63:0] SCRATCH_SIZE = 64'h00400000;
    localparam logic [63:0] OUTPUT_SIZE = 64'h004c0000;
    localparam logic [63:0] UV_OFFSET = 64'd2073600;
    localparam logic [64:0] BANK_BYTES = 65'h40000000;
    localparam logic [63:0] BASES[9] = '{
        64'h00000000, 64'h00400000, 64'h00800000, 64'h00c00000, 64'h01000000,
        64'h01500000, PACKET2, SCRATCH2, OUTPUT2};
    localparam logic [63:0] SIZES[9] = '{
        PACKET_SIZE, PACKET_SIZE, SCRATCH_SIZE, SCRATCH_SIZE, OUTPUT_SIZE,
        OUTPUT_SIZE, PACKET_SIZE, SCRATCH_SIZE, OUTPUT_SIZE};

    function automatic logic checked_layout();
        logic [64:0] a_end, b_end;
        if (BANK_BASE[4:0] != 0) return 0;
        for (int a = 0; a < 9; a++) begin
            a_end = {1'b0, BASES[a]} + {1'b0, SIZES[a]};
            if (BASES[a][4:0] != 0 || a_end > BANK_BYTES ||
                {1'b0, BANK_BASE} + a_end > 65'h10000000000000000)
                return 0;
            for (int b = a + 1; b < 9; b++) begin
                b_end = {1'b0, BASES[b]} + {1'b0, SIZES[b]};
                if ({1'b0, BASES[a]} < b_end && {1'b0, BASES[b]} < a_end)
                    return 0;
            end
        end
        return 1;
    endfunction
    localparam bit LAYOUT_OK = checked_layout();

    always_comb begin
        valid = LAYOUT_OK && slot < 3;
        packet = 0;
        scratch_y = 0;
        scratch_uv = 0;
        encoded = 0;
        if (valid) begin
            case (slot)
                0: begin
                    packet = BANK_BASE;
                    scratch_y = BANK_BASE + 64'h00800000;
                    encoded = BANK_BASE + 64'h01000000;
                end
                1: begin
                    packet = BANK_BASE + 64'h00400000;
                    scratch_y = BANK_BASE + 64'h00c00000;
                    encoded = BANK_BASE + 64'h01500000;
                end
                default: begin
                    packet = BANK_BASE + PACKET2;
                    scratch_y = BANK_BASE + SCRATCH2;
                    encoded = BANK_BASE + OUTPUT2;
                end
            endcase
            scratch_uv = scratch_y + UV_OFFSET;
        end
    end
endmodule
