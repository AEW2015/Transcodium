`timescale 1ns/1ps
// The registered FDCT inputs are 4x the signed, pre-transform residual.
// Retire one column a clock. Compare the block sum against 6*16*16.
module motion_count(
    input logic clk, clear, valid,
    input logic signed [17:0] column [0:15],
    output logic changed
);
    logic [3:0] pipe;
    logic signed [9:0] a [0:7];
    logic signed [10:0] b [0:3];
    logic signed [11:0] c [0:1];
    logic signed [12:0] d;
    logic signed [16:0] total;
    always_ff @(posedge clk) begin
        for (int i=0; i<8; i++)
            a[i] <= 10'($signed(column[i*2][10:2])) + 10'($signed(column[i*2+1][10:2]));
        for (int i=0; i<4; i++) b[i] <= 11'(a[i*2]) + 11'(a[i*2+1]);
        for (int i=0; i<2; i++) c[i] <= 12'(b[i*2]) + 12'(b[i*2+1]);
        d <= 13'(c[0]) + 13'(c[1]);
        if (clear) begin
            total <= 0;
            pipe <= 0;
        end else begin
            pipe <= {pipe[2:0],valid};
            if (pipe[3]) total <= total + 17'(d);
        end
    end
    assign changed = (total >= 17'sd1536 || total <= -17'sd1536);
endmodule

// Extend 30 to 120 pictures only while ALL inters are stable. Count
// accepted tile bytes. No software feedback, raw history or lookahead.
module interval_policy(
    input logic clk, reset, key, transfer, last, changed,
    output logic restart
);
    logic [19:0] bytes;
    logic [23:0] key_cost;
    logic [8:0] moving;
    logic [6:0] age;
    logic stable;
    wire [19:0] length = (&bytes) ? bytes : bytes+1'b1;
    // 20 * inter > 11 * key  iff  inter > 0.55 * key
    wire [24:0] trial = (25'(length) << 4) + (25'(length) << 2);
    wire quiet = stable && moving <= 408 && trial <= 25'(key_cost);
    assign restart = !key && (length >= 32768 || (!quiet && age >= 28) || age >= 118);
    always_ff @(posedge clk) begin
        if (reset) begin
            bytes <= 0;
            key_cost <= 0;
            moving <= 0;
            age <= 0;
            stable <= 0;
        end else if (last) begin // last is qualified by ready AND valid
            bytes <= 0;
            moving <= 0;
            if (key) begin
                key_cost <= (24'(length) << 3) + (24'(length) << 1) + 24'(length);
                age <= 0;
                stable <= 1;
            end else begin
                stable <= quiet;
                age <= age+1'b1;
            end
        end else begin
            if (transfer) bytes <= length;
            if (changed && !(&moving)) moving <= moving+1'b1;
        end
    end
endmodule
