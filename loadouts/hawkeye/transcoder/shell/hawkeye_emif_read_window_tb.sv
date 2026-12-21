`timescale 1ns/1ps

module hawkeye_emif_read_window_test #(parameter int MEM_WIDTH = 256) (
    input logic clk,
    output logic done = 0
);
    localparam logic [63:0] BASE = 64'h0200_0000;
    logic reset_n = 0, calibrated = 1, idle;
    logic arvalid = 0, arready, rvalid, rready = 0, rlast;
    logic [63:0] araddr = 0;
    logic [7:0] arlen = 0;
    logic [6:0] arid = 0, rid;
    logic [1:0] rresp;
    logic [255:0] rdata;
    logic amm_read, amm_ready, amm_readdatavalid = 0;
    logic [4:0] amm_address;
    logic [MEM_WIDTH-1:0] amm_readdata = 0;

    hawkeye_emif_read_window #(.MEM_WIDTH(MEM_WIDTH), .MEM_ADDR_WIDTH(5), .BANK_BASE(BASE),
                               .RANGE_SIZE(512), .DEPTH(8)) dut (.*);

    int clock_number = 0, received = 0, returned = 0, maximum_pending = 0;
    int delivery[20];
    logic [4:0] expected_address[20];
    logic prev_stall = 0;
    logic [4:0] stalled_address;
    assign amm_ready = clock_number % 4 != 1;

    function automatic logic [255:0] pattern(input int logical_word);
        return {8{32'h68a3_d701 + 32'(logical_word)}};
    endfunction

    always @(posedge clk) begin
        clock_number <= clock_number + 1;
        if (prev_stall && (!amm_read || amm_address !== stalled_address))
            $fatal(1, "AMM read address changed before acceptance");
        prev_stall <= amm_read && !amm_ready;
        stalled_address <= amm_address;
        if (amm_read && amm_ready) begin
            delivery[received] <= clock_number + 15;
            expected_address[received] <= amm_address;
            received <= received + 1;
        end
        amm_readdatavalid <= 0;
        if (returned < received && delivery[returned] == clock_number) begin
            amm_readdatavalid <= 1;
            if (MEM_WIDTH == 512)
                amm_readdata <= MEM_WIDTH'({pattern(int'(expected_address[returned]) * 2 + 1),
                                          pattern(int'(expected_address[returned]) * 2)});
            else
                amm_readdata <= MEM_WIDTH'(pattern(int'(expected_address[returned])));
            returned <= returned + 1;
        end
        if (received - returned > maximum_pending)
            maximum_pending <= received - returned;
    end

    task automatic submit(input logic [63:0] address, input logic [7:0] length, input logic [6:0] id);
        araddr = address;
        arlen = length;
        arid = id;
        arvalid = 1;
        do @(posedge clk); while (!arready);
        @(negedge clk);
        arvalid = 0;
    endtask

    task automatic retire(input logic [6:0] id, input logic last, input logic error, input int logical_word);
        while (!rvalid) @(negedge clk);
        repeat (2) begin
            if (rid != id || rlast != last || rresp != (error ? 2'b11 : 2'b00) ||
                rdata !== (error ? 256'd0 : pattern(logical_word)))
                $fatal(1, "unexpected or out-of-order %0d-bit response ID=%d RLAST=%b response=%b", MEM_WIDTH, rid, rlast, rresp);
            @(negedge clk);
        end
        rready = 1;
        @(negedge clk);
        rready = 0;
    endtask

    initial begin
        repeat (3) @(negedge clk);
        reset_n = 1;
        submit(BASE, 2, 7'd1);
        submit(BASE + 64'd128, 1, 7'd2);
        submit(BASE + 64'd480, 1, 7'd3);
        submit(BASE + 64'd256, 2, 7'd4);
        retire(7'd1, 0, 0, 0);
        retire(7'd1, 0, 0, 1);
        retire(7'd1, 1, 0, 2);
        retire(7'd2, 0, 0, 4);
        retire(7'd2, 1, 0, 5);
        retire(7'd3, 0, 1, 0);
        retire(7'd3, 1, 1, 0);
        retire(7'd4, 0, 0, 8);
        retire(7'd4, 0, 0, 9);
        retire(7'd4, 1, 0, 10);
        if (!idle || received != 8 || returned != 8 || maximum_pending < 5)
            $fatal(1, "read credit did not pipeline or retire in order");
        $display("HAWKEYE_EMIF_READ_WINDOW_PASS native_width=%0d outstanding=%0d", MEM_WIDTH, maximum_pending);
        done = 1;
    end
endmodule

module hawkeye_emif_read_window_tb;
    logic clk = 0;
    wire done_a, done_b;
    always #3 clk = ~clk;
    hawkeye_emif_read_window_test a (.clk, .done(done_a));
    hawkeye_emif_read_window_test #(.MEM_WIDTH(512)) b (.clk, .done(done_b));
    initial begin
        wait (done_a && done_b);
        $finish;
    end
    initial begin
        #60000;
        $fatal(1, "read-window regression timed out");
    end
endmodule
