module av1_camera_line_issue_tb;
    timeunit 1ns;
    timeprecision 1ns;
    logic clk = 0, rst = 1;
    logic [1:0] miss_valid;
    logic [27:0] miss_line[2];
    logic idle, response_valid, response_port, response_error;
    logic arvalid, arready;
    logic [32:0] araddr;
    logic [7:0] arlen;
    logic [6:0] arid;
    logic rvalid, rready;
    logic [6:0] rid;
    logic [1:0] rresp;
    logic rlast;

    av1_camera_line_issue dut (.*);

    task automatic tick;
        #2 clk = 1;
        #2 clk = 0;
        #1;
    endtask

    task automatic accept_address(input logic [27:0] line);
        for (int i = 0; i < 10 && !arvalid; i++) tick();
        for (int i = 0; i < 4; i++) begin
            if (!arvalid || araddr != {line, 5'b0} || arlen != 0 || arid != 2 || idle)
                $fatal(1, "AR offer changed before acceptance");
            tick();
        end
        arready = 1;
        tick();
        arready = 0;
    endtask

    task automatic drive_return(input logic finish, port, fault, input logic [6:0] id,
                                input logic [1:0] status);
        rvalid = 1;
        rlast = finish;
        rid = id;
        rresp = status;
        #1;
        if (!rready || idle || response_valid != finish)
            $fatal(1, "return epoch or terminal flag changed");
        if (finish && (response_port != port || response_error != fault))
            $fatal(1, "return owner or error changed");
        tick();
        rvalid = 0;
        if (finish) miss_valid[port] = 0;
        #1;
    endtask

    initial begin
        miss_valid = 0;
        miss_line = '{28'h1028000, 28'h1028040};
        arready = 0;
        rvalid = 0;
        rid = 0;
        rresp = 0;
        rlast = 0;
        tick();
        rst = 0;
        tick();
        if (!idle || rready) $fatal(1, "empty read controller accepted a response");
        miss_valid = 2'b11;
        accept_address(miss_line[0]);
        accept_address(miss_line[1]);
        repeat (20) begin
            tick();
            if (arvalid || idle || !rready) $fatal(1, "outstanding miss was duplicated or dropped");
        end
        drive_return(0, 0, 0, 7'd2, 0);
        repeat (4) tick();
        drive_return(1, 0, 1, 7'd2, 0);
        if (idle || !rready) $fatal(1, "malformed response consumed the other tile's request");
        drive_return(1, 1, 0, 7'd2, 0);
        if (!idle || rready) $fatal(1, "ordered reads did not drain");

        miss_line = '{28'h103fc00, 28'h103fd00};
        miss_valid = 2'b10;
        accept_address(miss_line[1]);
        miss_valid[0] = 1;
        for (int i = 0; i < 10 && !arvalid; i++) tick();
        if (!arvalid || araddr != {miss_line[0], 5'b0}) $fatal(1, "second pipe offer missing");
        arready = 1;
        drive_return(1, 1, 1, 7'd3, 0);
        arready = 0;
        drive_return(1, 0, 1, 7'd2, 2);
        if (!idle || rready || arvalid) $fatal(1, "simultaneous issue and retirement lost the drain");
        $display("AV1_NATIVE_LINE_ISSUE_PASS reads=4 overlap=2 nonterminal_faults=1 terminal_faults=2");
        $finish;
    end
endmodule
