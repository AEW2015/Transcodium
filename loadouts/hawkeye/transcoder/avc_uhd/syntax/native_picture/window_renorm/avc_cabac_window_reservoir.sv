// Keep the oldest bit at the top. Refill and arithmetic retirement are independent.
module avc_cabac_window_reservoir #(
    parameter int BITS = 16,
    parameter int REFILL_BITS = 8
) (
    input logic clk, clear,
    input logic fill_valid,
    output logic fill_ready,
    input logic [REFILL_BITS-1:0] fill_data,
    input logic [3:0] fill_count,
    input logic [3:0] take_count,
    output logic [8:0] window_data,
    output logic [3:0] window_count
);
    localparam int COUNT_BITS = $clog2(BITS + 1);
    logic [BITS-1:0] stored, remaining, new_bits;
    logic [COUNT_BITS-1:0] count, remaining_count;

    assign remaining_count = count - COUNT_BITS'(take_count);
    assign remaining = stored << take_count;
    assign new_bits = {fill_data, {(BITS-REFILL_BITS){1'b0}}} >> remaining_count;
    assign window_data = stored[BITS-1 -: 9];
    assign window_count = count >= COUNT_BITS'(9) ? 4'd9 : 4'(count);
    assign fill_ready = !clear && remaining_count <= COUNT_BITS'(BITS - REFILL_BITS);

    always_ff @(posedge clk) begin
        if (clear) begin
            count <= '0;
            stored <= '0;
        end else if (fill_valid && fill_ready) begin
            // Producers zero unused low lanes when fill_count is shorter than REFILL_BITS.
            count <= remaining_count + COUNT_BITS'(fill_count);
            stored <= remaining | new_bits;
        end else if (take_count != 0) begin
            count <= remaining_count;
            stored <= remaining;
        end
    end
endmodule
