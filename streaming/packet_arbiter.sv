// Round-robin selection between complete packets with byte-wide ready/valid lanes.
module packet_arbiter #(
    parameter int LANES = 4,
    localparam int LANE_BITS = LANES > 1 ? $clog2(LANES) : 1
) (
    input  logic                 clk, rst,
    input  logic [LANES-1:0]      lane_valid, lane_first, lane_last,
    output logic [LANES-1:0]      lane_ready,
    input  logic [LANES*8-1:0]    lane_data,
    output logic                 out_valid,
    input  logic                 out_ready,
    output logic [7:0]           out_data,
    output logic                 out_first, out_last,
    output logic [LANE_BITS-1:0] out_lane
);
    logic locked;
    logic [LANE_BITS-1:0] owner, next_lane, selected, next_valid_lane;

    always_comb begin
        next_valid_lane = next_lane;
        for (int step = LANES - 1; step >= 0; step--) begin
            int candidate;
            candidate = int'(next_lane) + step;
            if (candidate >= LANES) candidate = candidate - LANES;
            if (lane_valid[candidate]) next_valid_lane = LANE_BITS'(candidate);
        end
    end

    assign selected = locked ? owner : next_valid_lane;
    assign out_valid = !rst && lane_valid[selected];
    assign out_data = lane_data[8 * int'(selected) +: 8];
    assign out_first = out_valid && lane_first[selected];
    assign out_last = out_valid && lane_last[selected];
    assign out_lane = selected;

    always_comb begin
        lane_ready = '0;
        if (out_ready && !rst) lane_ready[selected] = 1;
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            locked <= 0;
            owner <= 0;
            next_lane <= 0;
        end else if (out_valid) begin
            if (out_ready && out_last) begin
                locked <= 0;
                next_lane <= selected == LANE_BITS'(LANES - 1) ? '0 : selected + 1'b1;
            end else begin
                // Reserve the grant even when the first byte is under backpressure.
                owner <= selected;
                locked <= 1;
            end
        end
    end
endmodule
