// Private three-lane ordered NAL word join. All data is little-endian.
// The lanes supply 1..4 valid bytes and mark the last word of each NAL.
// Final output is the sole allowed partial access-unit word.
module ordered_nal_word_join (
    input logic clk, reset,
    input logic [2:0] in_valid,
    output logic [2:0] in_ready,
    input logic [2:0][31:0] in_data,
    input logic [2:0][2:0] in_count,
    input logic [2:0] in_last,
    output logic out_valid,
    input logic out_ready,
    output logic [31:0] out_data,
    output logic [2:0] out_count,
    output logic out_last,
    output logic fault
);
    logic [63:0] reservoir;
    logic [3:0] used;
    logic [1:0] lane;
    logic finished;
    logic pop, push;
    logic [3:0] remaining;
    logic [31:0] selected_mask;
    logic [63:0] shifted, appended;

    assign out_valid = !reset && !fault && (used >= 4 || (finished && used != 0));
    assign out_count = finished && used <= 4 ? 3'(used) : 3'd4;
    assign out_last = out_valid && finished && used <= 4;
    assign out_data = reservoir[31:0];
    assign pop = out_valid && out_ready;
    assign remaining = used - (pop ? 4'(out_count) : 4'd0);
    always_comb begin
        in_ready = '0;
        if (!reset && !fault && !finished && lane < 3 &&
            !(out_valid && !out_ready) && remaining <= 4)
            in_ready[lane] = 1'b1;
    end
    assign push = lane < 3 && in_valid[lane] && in_ready[lane];
    always_comb begin
        case (in_count[lane])
            3'd1: selected_mask = 32'h000000ff;
            3'd2: selected_mask = 32'h0000ffff;
            3'd3: selected_mask = 32'h00ffffff;
            default: selected_mask = 32'hffffffff;
        endcase
        shifted = reservoir >> (pop ? 8*out_count : 0);
        appended = 64'(in_data[lane] & selected_mask) << (8*remaining);
    end
    always_ff @(posedge clk) begin
        if (reset) begin
            reservoir <= '0;
            used <= 0;
            lane <= 0;
            finished <= 0;
            fault <= 0;
        end else begin
            if (push && (in_count[lane] == 0 || in_count[lane] > 4)) begin
                fault <= 1;
            end else begin
                if (push || pop) begin
                    reservoir <= shifted | (push ? appended : 64'd0);
                    used <= remaining + (push ? 4'(in_count[lane]) : 4'd0);
                end
                if (push && in_last[lane]) begin
                    if (lane == 2) finished <= 1;
                    else lane <= lane + 1'b1;
                end
            end
        end
    end
endmodule
