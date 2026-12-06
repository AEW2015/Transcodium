// Simulation model of the side-feed timing used by the ES reference.
// Use the generated Intel model or actual hardware to qualify the atom.
module tensor_gate_tensor (
    input logic clk, clr0, clr1, ena,
    input logic load_bb_one, load_bb_two, load_buf_sel,
    input logic [7:0] data_in_1, data_in_2, data_in_3, data_in_4, data_in_5,
    input logic [7:0] data_in_6, data_in_7, data_in_8, data_in_9, data_in_10,
    input logic [7:0] side_in_1, side_in_2,
    output logic signed [31:0] fxp32_col_1, fxp32_col_2
);
    logic [3:0] preload;
    logic previous_load;
    logic signed [7:0] weights [2][10];
    logic signed [7:0] data [10];
    logic signed [31:0] a [4], b [4];
    logic signed [31:0] col_a, col_b;
    assign data = '{data_in_1,data_in_2,data_in_3,data_in_4,data_in_5,
                    data_in_6,data_in_7,data_in_8,data_in_9,data_in_10};
    assign fxp32_col_1 = a[3];
    assign fxp32_col_2 = b[3];
    always_comb begin
        col_a = 0;
        col_b = 0;
        for (int lane = 0; lane < 10; ++lane) begin
            col_a += data[lane] * weights[0][lane];
            col_b += data[lane] * weights[1][lane];
        end
    end
    always_ff @(posedge clk) begin
        if (clr0 || clr1) begin
            preload <= 0;
            previous_load <= 0;
        end else if (ena) begin
            assert (!load_bb_two && !load_buf_sel);
            previous_load <= load_bb_one;
            if (load_bb_one && !previous_load) preload <= 1;
            else if (preload != 0) begin
                if (preload >= 3) begin
                    weights[preload[0]][4 - ((int'(preload) - 3) / 2)] <= side_in_1;
                    weights[preload[0]][9 - ((int'(preload) - 3) / 2)] <= side_in_2;
                end
                preload <= preload == 12 ? 0 : preload + 1'b1;
            end
            a[0] <= col_a;
            b[0] <= col_b;
            for (int stage = 1; stage < 4; ++stage) begin
                a[stage] <= a[stage-1];
                b[stage] <= b[stage-1];
            end
        end
    end
endmodule
