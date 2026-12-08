// Track acknowledged scaler lines without changing the fitted logic.
module hawkeye_surface_fence_probe (
    input logic clk, rst, launch, awvalid, awready, bvalid, bready,
    input logic done_valid, done_ready, surface_valid,
    input logic [32:0] surface_base, awaddr,
    input logic [1:0] bresp,
    input logic [6:0] bid
);
    localparam int LUMA_LINES = 1080 * 60;
    localparam int FRAME_LINES = LUMA_LINES + 540 * 60;
    localparam int STRIPES = 17;
    int line_queue[$];
    int stripe_lines[STRIPES];
    bit [FRAME_LINES-1:0] acknowledged;
    logic [32:0] base;
    int sequence_id, line_index, stripe, stripe_size;

    always @(posedge clk) begin
        if (rst) begin
            sequence_id = -1;
            line_queue.delete();
        end else begin
            if (launch) begin
                if (line_queue.size() != 0) $fatal(1, "new surface started with outstanding write responses");
                sequence_id++;
                base = surface_base;
                acknowledged = '0;
                foreach (stripe_lines[index]) stripe_lines[index] = 0;
                $display("PRORES_STRIPE_LAUNCH sequence=%0d ns=%0t", sequence_id, $time);
            end
            if (awvalid && awready) begin
                if (awaddr < base || awaddr[4:0] != 0 || awaddr - base >= 33'(32 * FRAME_LINES))
                    $fatal(1, "scaler write outside the active surface");
                line_queue.push_back(int'((awaddr - base) >> 5));
            end
            if (bvalid && bready) begin
                if (line_queue.size() == 0) $fatal(1, "scaler response has no address");
                line_index = line_queue.pop_front();
                if (bresp == 0 && bid == 0) begin
                    if (acknowledged[line_index]) $fatal(1, "scaler acknowledged a duplicate line");
                    acknowledged[line_index] = 1'b1;
                    stripe = line_index < LUMA_LINES ? line_index / (64 * 60) :
                             (line_index - LUMA_LINES) / (32 * 60);
                    stripe_lines[stripe]++;
                    stripe_size = stripe == STRIPES - 1 ? (56 + 28) * 60 : (64 + 32) * 60;
                    if (stripe_lines[stripe] == stripe_size)
                        $display("PRORES_STRIPE_FENCED sequence=%0d stripe=%0d lines=%0d ns=%0t",
                                 sequence_id, stripe, stripe_size, $time);
                end
            end
            if (done_valid && done_ready && surface_valid) begin
                if (line_queue.size() != 0 || !(&acknowledged)) $fatal(1, "scaler published an incomplete surface");
                $display("PRORES_STRIPE_SURFACE sequence=%0d ns=%0t", sequence_id, $time);
            end
        end
    end
endmodule

bind prores_half_nv12_bank2b hawkeye_surface_fence_probe surface_fence_probe (
    .clk, .rst, .launch, .awvalid, .awready, .bvalid, .bready, .done_valid,
    .done_ready, .surface_valid, .surface_base, .awaddr, .bresp, .bid
);
