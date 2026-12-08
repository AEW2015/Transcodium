`define TRACE_WIDTH MEM_WIDTH
`define TRACE_MODE INTERLEAVED
`timescale 1ns/1ps

module hawkeye_emif_batch_test #(
    parameter int MEM_WIDTH = 256,
    parameter bit INTERLEAVED = 0
) (input logic clk, output logic done = 0);
    localparam int MEM_BYTES = MEM_WIDTH / 8;
    localparam int MEM_SHIFT = $clog2(MEM_BYTES);
    logic reset_n = 0, calibrated = 1, idle;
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
    logic [4:0] amm_address;
    logic [MEM_WIDTH-1:0] amm_writedata, amm_readdata = 0;
    logic [MEM_BYTES-1:0] amm_byteenable;
    logic [6:0] amm_burstcount;

    hawkeye_emif_batch #(.PIPELINE_VERIFY(MEM_WIDTH == 256), .MEM_WIDTH(MEM_WIDTH), .MEM_ADDR_WIDTH(5), .RANGE_SIZE(512), .DEPTH(8),
                         .READ_WINDOW(INTERLEAVED ? 8 : 1), .INTERLEAVE_READS(INTERLEAVED)) dut (.*);

    logic [MEM_WIDTH-1:0] memory[32];
    logic [4:0] read_addresses[64];
    int read_delivery[64];
    int cycle = 0, reads = 0, writes = 0, returned = 0, max_pending = 0;
    logic measure_mixed = 0;
    int mixed_pending = 0;
    logic corrupt = 0;
    logic corrupt_upper = 0;
    logic stalled = 0;
    logic [MEM_BYTES+MEM_WIDTH+6:0] last_command;
    wire [MEM_BYTES+MEM_WIDTH+6:0] command = {amm_read, amm_write, amm_address,
        amm_write ? amm_writedata : MEM_WIDTH'(0), amm_byteenable};
    assign amm_ready = cycle % 5 != 2;

    always @(posedge clk) begin
        cycle <= cycle + 1;
        if (stalled && last_command !== command)
            $fatal(1, "%0d-bit batch AMM command changed while stalled", MEM_WIDTH);
        stalled <= (amm_read || amm_write) && !amm_ready;
        last_command <= command;
        if (amm_write && amm_read)
            $fatal(1, "read and write issued on one native command port");
        if ((amm_read || amm_write) && amm_burstcount != 1)
            $fatal(1, "unexpected native burstcount");
        if (amm_write && amm_ready) begin
            writes <= writes + 1;
            for (int lane = 0; lane < MEM_BYTES; lane++)
                if (amm_byteenable[lane])
                    memory[amm_address][lane*8 +: 8] <= amm_writedata[lane*8 +: 8];
        end
        if (amm_read && amm_ready) begin
            read_addresses[reads] <= amm_address;
            read_delivery[reads] <= cycle + 14;
            reads <= reads + 1;
        end
        amm_readdatavalid <= 0;
        if (returned < reads && cycle == read_delivery[returned]) begin
            amm_readdatavalid <= 1;
            amm_readdata <= memory[read_addresses[returned]] ^ (corrupt ? MEM_WIDTH'(1) : '0) ^
                ((MEM_WIDTH == 512 && corrupt_upper) ? (MEM_WIDTH'(1) << 256) : '0);
            returned <= returned + 1;
        end
        if (reads - returned > max_pending)
            max_pending <= reads - returned;
        if (measure_mixed && reads - returned > mixed_pending)
            mixed_pending <= reads - returned;
    end

    task automatic enqueue(input logic [63:0] address, input logic [6:0] id,
                           input logic [31:0] word, input logic [31:0] keep);
        logic aw_done, w_done;
        aw_done = 0;
        w_done = 0;
        awaddr = address;
        awid = id;
        wdata = {8{word}};
        wstrb = keep;
        awvalid = 1;
        wvalid = 1;
        while (!(aw_done && w_done)) begin
            @(posedge clk);
            aw_done = aw_done || awready;
            w_done = w_done || wready;
            @(negedge clk);
            awvalid = !aw_done;
            wvalid = !w_done;
        end
    endtask

    task automatic retire(input logic [6:0] id, input logic [1:0] code);
        while (!bvalid) @(negedge clk);
        repeat (3) begin
            if (!bvalid || bid != id || bresp != code || idle)
                $fatal(1, "%0d-bit wrong write completion id=%d expected=%d status=%b expected=%b", MEM_WIDTH,
                       bid, id, bresp, code);
            @(negedge clk);
        end
        bready = 1;
        @(negedge clk);
        bready = 0;
    endtask


    always @(posedge clk) begin
        if (reset_n)
            $display("CYCLE mode=%0d/%0d n=%0d handshakes=%h native=%h b=%h r=%h status=%h",
                     `TRACE_WIDTH, `TRACE_MODE, cycle,
                     {awvalid, awready, wvalid, wready, dut.arvalid, dut.arready, bvalid, bready, dut.rvalid, dut.rready},
                     {amm_read, amm_write, amm_ready, amm_address, amm_write ? amm_writedata : `TRACE_WIDTH'(0), amm_byteenable},
                     bvalid ? {bid, bresp} : 9'd0, dut.rvalid ? {dut.rid, dut.rresp, dut.rlast, dut.rdata} : 266'd0, dut.state);
    end

    initial begin
        for (int index = 0; index < 32; index++) memory[index] = '0;
        repeat (2) @(negedge clk);
        reset_n = 1;
        enqueue(0, 7'd1, 32'h0f11bc05, '1);
        enqueue(32, 7'd2, 32'h389cab32, 32'hffff_000f);
        enqueue(64, 7'd3, 32'h2e998cbc, '1);
        enqueue(96, 7'd4, 32'h4ff2f249, '1);
        for (int id = 1; id <= 4; id++) retire(7'(id), 2'b00);
        if (max_pending < 4 || reads != 4 || writes != 4)
            $fatal(1, "readback was not pipelined");

        enqueue(128, 7'd5, 32'h4e91abc1, '1);
        enqueue(128, 7'd6, 32'hc2b98fe7, '1);
        retire(7'd5, 2'b00);
        retire(7'd6, 2'b00);
        if (memory[128 >> MEM_SHIFT][255:0] !== {8{32'hc2b98fe7}})
            $fatal(1, "same-address writes retired out of order");

        enqueue(512, 7'd7, 32'd1, '1);
        enqueue(128, 7'd8, 32'd2, '0);
        retire(7'd7, 2'b11);
        retire(7'd8, 2'b00);
        if (reads != 6 || writes != 6)
            $fatal(1, "range or zero-strobe operations reached EMIF");

        corrupt = 1;
        enqueue(192, 7'd9, 32'ha7d703db, '1);
        retire(7'd9, 2'b10);
        corrupt = 0;
        araddr = 128;
        arid = 7'd21;
        arvalid = 1;
        do @(posedge clk); while (!arready);
        @(negedge clk);
        arvalid = 0;
        while (!rvalid) @(negedge clk);
        if (rdata !== {8{32'hc2b98fe7}} || !rlast || rid != 7'd21 || rresp != 0)
            $fatal(1, "read path lost AXI response after batch recovery");
        rready = 1;
        @(negedge clk);
        if (!idle)
            $fatal(1, "batch adapter failed to retire all credit");
        if (INTERLEAVED) begin
            rready = 0;
            measure_mixed = 1;
            enqueue(224, 7'd34, 32'h7128_dcca, '1);
            wait (amm_write);
            @(negedge clk);
            araddr = 128;
            arid = 7'd35;
            arvalid = 1;
            do @(posedge clk); while (!arready);
            @(negedge clk);
            arvalid = 0;
            retire(7'd34, 2'b00);
            while (!rvalid) @(negedge clk);
            if (mixed_pending < 2 || !rlast || rid != 7'd35 || rresp != 0 || rdata !== {8{32'hc2b98fe7}})
                $fatal(1, "mixed response mismatch pending=%0d id=%0d last=%b error=%b data=%h",
                       mixed_pending, rid, rlast, rresp, rdata);
            rready = 1;
            @(negedge clk);
            if (!idle) $fatal(1, "mixed native commands failed to drain");
        end
        if (MEM_WIDTH == 512) begin
            // The same 512-bit native address serves both half-word
            // verifications. Consecutive responses must retain their
            // logical AXI IDs and write masks even when one mismatches.
            corrupt_upper = 1;
            enqueue(256, 7'd41, 32'h533ae371, '1);
            enqueue(288, 7'd42, 32'hf1b2c3d4, '1);
            retire(7'd41, 2'b00);
            retire(7'd42, 2'b10);
            if (!idle) $fatal(1, "comparison queue did not drain before returning to idle");
            enqueue(320, 7'd43, 32'h44176921, '1);
            enqueue(352, 7'd44, 32'h553859a4, 32'hffff_fffe);
            retire(7'd43, 2'b00);
            retire(7'd44, 2'b00);
            corrupt_upper = 0;
            $display("BANK_B_VERIFY_PAIR_PASS interleaved=%0d upper_fault_preserves_id_and_keep", INTERLEAVED);
        end
        rready = 0;
        enqueue(160, 7'd50, 32'h70a9_b440, '1);
        enqueue(160 + 32 * MEM_BYTES, 7'd51, 32'h136e_9525, '1);
        retire(7'd50, 2'b00);
        retire(7'd51, 2'b11);
        if (memory[160 >> MEM_SHIFT][(MEM_WIDTH == 512 ? 256 : 0) +: 256] !== {8{32'h70a9_b440}})
            $fatal(1, "aliased invalid write modified the previous legal word");
        if (!idle) $fatal(1, "write admission leaked credit");
        $display("HAWKEYE_EMIF_BATCH_PASS native_width=%0d readback_outstanding=%0d mixed_outstanding=%0d",
                 MEM_WIDTH, max_pending, mixed_pending);
        done = 1;
    end
endmodule

module hawkeye_emif_batch_tb;
    logic clk = 0;
    wire done_a, done_b, done_a_mixed, done_b_mixed;
    always #3 clk = ~clk;
    hawkeye_emif_batch_test a (.clk, .done(done_a));
    hawkeye_emif_batch_test #(.MEM_WIDTH(512)) b (.clk, .done(done_b));
    hawkeye_emif_batch_test #(.INTERLEAVED(1)) a_mixed (.clk, .done(done_a_mixed));
    hawkeye_emif_batch_test #(.MEM_WIDTH(512), .INTERLEAVED(1)) b_mixed (.clk, .done(done_b_mixed));
    initial begin
        wait (done_a && done_b && done_a_mixed && done_b_mixed);
        $finish;
    end
    initial begin
        #50000;
        $fatal(1, "batch adapter regression timed out");
    end
endmodule
