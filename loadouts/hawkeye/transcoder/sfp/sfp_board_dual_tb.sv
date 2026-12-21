`timescale 1ns/1ps

// Exercise the two distinct fixed-pattern framers used by the board RTL.
module sfp_board_dual_tb;
    logic clk = 0;
    always #3.2 clk = ~clk;

    logic enable0 = 0, enable1 = 0, corrupt1 = 0;
    wire [63:0] data0, data1;
    wire [7:0] ctrl0, ctrl1;
    wire [63:0] damaged1 = data1 ^ {63'b0, corrupt1 && (ctrl1 == 8'h00)};
    logic [31:0] previous_data1 = 32'h07070707;
    logic [3:0] previous_ctrl1 = 4'hf;
    wire good0, good1, error0, error1;
    wire [79:0] first_error0, first_error1;

    always_ff @(posedge clk) begin
        previous_data1 <= damaged1[63:32];
        previous_ctrl1 <= ctrl1[7:4];
    end

    sfp_frame_test #(.PORT(1'b0)) port0 (
        .tx_clk(clk), .tx_enable(enable0), .tx_data(data0), .tx_ctrl(ctrl0),
        .rx_clk(clk), .rx_valid(1'b1), .rx_link(1'b1),
        .rx_data(data0), .rx_ctrl(ctrl0),
        .frames_ok(good0), .frame_error(error0), .first_error(first_error0)
    );
    sfp_frame_test #(.PORT(1'b1)) port1 (
        .tx_clk(clk), .tx_enable(enable1), .tx_data(data1), .tx_ctrl(ctrl1),
        .rx_clk(clk), .rx_valid(1'b1), .rx_link(1'b1),
        .rx_data({damaged1[31:0], previous_data1}),
        .rx_ctrl({ctrl1[3:0], previous_ctrl1}),
        .frames_ok(good1), .frame_error(error1), .first_error(first_error1)
    );

    initial begin
        repeat (10) @(negedge clk);
        enable0 = 1;
        repeat (7) @(negedge clk);
        enable1 = 1;
        repeat (1024 * 128 + 32) @(negedge clk);
        if (!good0 || !good1 || error0 || error1)
            $fatal(1, "Board fixed-pattern ports did not both qualify");

        corrupt1 = 1;
        repeat (140) @(negedge clk);
        if (!good0 || error0 || !error1 || first_error0 != '0 ||
            first_error1 != {3'd1, 1'b1, 4'd1, 8'h00, 64'h0002010000000003})
            $fatal(1, "Corruption in the lane-4 board port was not isolated");
        $display("BOARD_DUAL_PORT: PASS");
        $finish;
    end
endmodule
