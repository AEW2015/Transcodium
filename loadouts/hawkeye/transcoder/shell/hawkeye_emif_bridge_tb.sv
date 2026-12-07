`timescale 1ns/1ps

module hawkeye_emif_bridge_test #(
    parameter int MEM_WIDTH = 256,
    parameter int READ_CHUNK = 1,
    parameter logic [63:0] BASE = 0
) (
    input logic clk,
    output logic done = 0
);
    localparam int MEM_ADDR_WIDTH = 5;
    localparam int MEM_BYTES = MEM_WIDTH / 8;
    localparam logic [63:0] RANGE_SIZE = 64'h100;
    localparam logic [255:0] FIRST = {8{32'h1287cd9a}};
    localparam logic [255:0] SECOND = {8{32'haced0547}};
    localparam logic [255:0] THIRD = {8{32'hff022c81}};
    localparam logic [31:0] MASK = 32'hf0f0_c303;

    logic reset_n = 0, calibrated = 0, idle;
    logic awvalid = 0, awready, wvalid = 0, wready;
    logic [63:0] awaddr = 0;
    logic [6:0] awid = 0, bid;
    logic [255:0] wdata = 0;
    logic [31:0] wstrb = 0;
    logic bvalid, bready = 0;
    logic [1:0] bresp;
    logic arvalid = 0, arready, rvalid, rready = 0, rlast;
    logic [63:0] araddr = 0;
    logic [7:0] arlen = 0;
    logic [6:0] arid = 0, rid;
    logic [1:0] rresp;
    logic [255:0] rdata;
    logic amm_read, amm_write, amm_ready, amm_readdatavalid = 0;
    logic [MEM_ADDR_WIDTH-1:0] amm_address;
    logic [MEM_WIDTH-1:0] amm_writedata, amm_readdata = 0;
    logic [MEM_BYTES-1:0] amm_byteenable;
    logic [6:0] amm_burstcount;

    hawkeye_emif_bridge #(.MEM_WIDTH(MEM_WIDTH), .MEM_ADDR_WIDTH(MEM_ADDR_WIDTH),
                          .BANK_BASE(BASE), .RANGE_BASE(BASE), .RANGE_SIZE(RANGE_SIZE), .READ_CHUNK(READ_CHUNK)) dut (.*);

    logic [MEM_WIDTH-1:0] memory[1 << MEM_ADDR_WIDTH];
    logic [7:0] cycle = 0;
    int reads = 0, writes = 0, native_read_commands = 0;
    logic [2:0] read_delay = 0;
    logic [6:0] returning_beats = 0;
    logic [MEM_ADDR_WIDTH-1:0] read_address;
    logic corrupt_low_read = 0;
    logic command_stalled = 0;
    logic [MEM_ADDR_WIDTH+MEM_WIDTH+MEM_BYTES+1:0] stalled_command, command;
    assign amm_ready = cycle[1:0] != 1 && cycle[1:0] != 2;
    assign command = {amm_read, amm_write, amm_address, amm_writedata, amm_byteenable};

    always @(posedge clk) begin
        cycle <= cycle + 1'b1;
        if (command_stalled && command !== stalled_command)
            $fatal(1, "%0d-bit EMIF command changed during waitrequest", MEM_WIDTH);
        command_stalled <= (amm_read || amm_write) && !amm_ready;
        stalled_command <= command;
        if ((amm_write && amm_burstcount != 1) || (amm_read && (amm_burstcount == 0 || int'(amm_burstcount) > READ_CHUNK)))
            $fatal(1, "unexpected native burst length");
        if (amm_write && amm_ready) begin
            writes <= writes + 1;
            for (int byte_index = 0; byte_index < MEM_BYTES; byte_index++)
                if (amm_byteenable[byte_index])
                    memory[amm_address][8*byte_index +: 8] <= amm_writedata[8*byte_index +: 8];
        end
        if (amm_read && amm_ready) begin
            if (read_delay != 0)
                $fatal(1, "more than one outstanding native read");
            reads <= reads + int'(amm_burstcount);
            native_read_commands <= native_read_commands + 1;
            read_delay <= 3;
            read_address <= amm_address;
            returning_beats <= amm_burstcount;
        end else if (read_delay == 1 && returning_beats > 1) begin
            read_address <= read_address + 1'b1;
            returning_beats <= returning_beats - 1'b1;
        end else if (read_delay != 0) begin
            read_delay <= read_delay - 1'b1;
        end
        amm_readdatavalid <= read_delay == 1;
        if (read_delay == 1)
            amm_readdata <= memory[read_address] ^ (corrupt_low_read ? MEM_WIDTH'(1) : '0);
    end

    task automatic write_address(input logic [63:0] address, input logic [6:0] id);
        awaddr = address;
        awid = id;
        awvalid = 1;
        do @(posedge clk); while (!awready);
        @(negedge clk);
        awvalid = 0;
    endtask

    task automatic write_payload(input logic [255:0] data, input logic [31:0] keep);
        wdata = data;
        wstrb = keep;
        wvalid = 1;
        do @(posedge clk); while (!wready);
        @(negedge clk);
        wvalid = 0;
    endtask

    task automatic check_write(input logic [6:0] id, input logic [1:0] response, input int count);
        do @(negedge clk); while (!bvalid);
        repeat (2) begin
            if (bid != id || bresp != response || !bvalid || idle || reads != count)
                $fatal(1, "%0d-bit B response/fence mismatch for AXI ID %0d", MEM_WIDTH, id);
            @(negedge clk);
        end
        bready = 1;
        @(negedge clk);
        bready = 0;
    endtask

    task automatic read_address_set(input logic [63:0] address, input logic [7:0] length,
                                    input logic [6:0] id);
        araddr = address;
        arlen = length;
        arid = id;
        arvalid = 1;
        do @(posedge clk); while (!arready);
        @(negedge clk);
        arvalid = 0;
    endtask

    task automatic check_read(input logic [6:0] id, input logic [1:0] response, input logic last,
                              input logic [255:0] expected);
        while (!rvalid) @(negedge clk);
        repeat (2) begin
            if (!rvalid || rid != id || rresp != response || rlast != last || rdata !== expected)
                $fatal(1, "%0d-bit R response mismatch for AXI ID %0d", MEM_WIDTH, id);
            @(negedge clk);
        end
        rready = 1;
        @(negedge clk);
        rready = 0;
    endtask

    logic [255:0] masked_second;
    initial begin
        for (int address = 0; address < (1 << MEM_ADDR_WIDTH); address++)
            memory[address] = '0;
        masked_second = 0;
        for (int byte_index = 0; byte_index < 32; byte_index++)
            if (MASK[byte_index])
                masked_second[8*byte_index +: 8] = SECOND[8*byte_index +: 8];
        repeat (2) @(negedge clk);
        reset_n = 1;
        @(negedge clk);
        if (awready || wready || arready || idle)
            $fatal(1, "EMIF accepted traffic before calibration");
        calibrated = 1;

        write_address(BASE, 7'd5);
        repeat (2) @(negedge clk);
        write_payload(FIRST, '1);
        check_write(7'd5, 2'b00, 1);

        write_payload(SECOND, MASK);
        repeat (3) @(negedge clk);
        write_address(BASE + 64'd32, 7'd9);
        check_write(7'd9, 2'b00, 2);

        read_address_set(BASE, 8'd1, 7'd11);
        check_read(7'd11, 2'b00, 0, FIRST);
        check_read(7'd11, 2'b00, 1, masked_second);
        if (native_read_commands != ((MEM_WIDTH == 256 && READ_CHUNK > 1) ? 3 : 4))
            $fatal(1, "AXI two-beat read did not use the selected native chunk length");

        write_address(BASE + 64'd4, 7'd12);
        write_payload(THIRD, '1);
        check_write(7'd12, 2'b11, 4);
        write_address(BASE + 64'd32, 7'd13);
        write_payload(THIRD, '0);
        check_write(7'd13, 2'b00, 4);

        read_address_set(BASE + RANGE_SIZE - 64'd32, 8'd1, 7'd14);
        check_read(7'd14, 2'b11, 0, '0);
        check_read(7'd14, 2'b11, 1, '0);
        read_address_set(64'hffff_ffff_ffff_ffe0, 8'd1, 7'd15);
        check_read(7'd15, 2'b11, 0, '0);
        check_read(7'd15, 2'b11, 1, '0);
        if (reads != 4 || writes != 2)
            $fatal(1, "invalid commands reached EMIF");

        corrupt_low_read = 1;
        write_address(BASE + 64'd64, 7'd16);
        write_payload(THIRD, '1);
        check_write(7'd16, 2'b10, 5);
        if (!idle || writes != 3)
            $fatal(1, "faulting readback did not retire correctly");
        $display("HAWKEYE_EMIF_BRIDGE_PASS native_width=%0d reads=%0d writes=%0d", MEM_WIDTH, reads, writes);
        done = 1;
    end
endmodule

module hawkeye_emif_bridge_tb;
    logic clk = 0;
    wire done_a, done_b, done_chunk;
    always #3 clk = ~clk;
    hawkeye_emif_bridge_test a (.clk, .done(done_a));
    hawkeye_emif_bridge_test #(.MEM_WIDTH(512), .BASE(64'h4000_0000)) b (.clk, .done(done_b));
    hawkeye_emif_bridge_test #(.READ_CHUNK(8)) c (.clk, .done(done_chunk));
    initial begin
        wait (done_a && done_b && done_chunk);
        $finish;
    end
    initial begin
        #10000;
        $fatal(1, "EMIF bridge regression timed out");
    end
endmodule
