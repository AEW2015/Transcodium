// Keep the three fractional phase weight sets resident. Route results in the
// original issue order even when a phase's first request must preload it.
module hevc_luma_resident (
    input  logic clk, reset, in_valid,
    output logic in_ready,
    input  logic [1:0] phase,
    input  logic [71:0] pixels,
    output logic out_valid,
    input  logic out_ready,
    output logic signed [31:0] sum_a, sum_b,
    output logic issue, loading
);
    logic [1:0] tags [8], next_phase;
    logic [2:0] head, tail;
    logic [3:0] count;
    logic [3:0] accepts, valid, loads;
    logic signed [31:0] lane_a [4], lane_b [4];
    logic room, retire;

    assign room = !reset && count < 8;
    assign in_ready = room && accepts[phase];
    assign issue = in_valid && in_ready;
    assign next_phase = tags[head];
    assign out_valid = !reset && count != 0 && valid[next_phase];
    assign retire = out_valid && out_ready;
    assign sum_a = lane_a[next_phase];
    assign sum_b = lane_b[next_phase];
    assign loading = |loads;

    for (genvar index = 0; index < 4; index++) begin : filter_bank
        hevc_luma_pair #(.NATIVE(index != 0)) filter (
            .clk(clk), .reset(reset), .in_valid(in_valid && room && phase == 2'(index)),
            .in_ready(accepts[index]), .phase(2'(index)), .pixels(pixels),
            .out_valid(valid[index]), .out_ready(retire && next_phase == 2'(index)),
            .sum_a(lane_a[index]), .sum_b(lane_b[index]), .issue(), .loading(loads[index])
        );
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            head <= 0;
            tail <= 0;
            count <= 0;
        end else begin
            if (issue) begin
                tags[tail] <= phase;
                tail <= tail + 1'b1;
            end
            if (retire) head <= head + 1'b1;
            count <= count + {3'b0, issue} - {3'b0, retire};
        end
    end
endmodule
