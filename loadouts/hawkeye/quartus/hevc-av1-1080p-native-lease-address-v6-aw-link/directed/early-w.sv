`define TRACE_WIDTH 256
`define TRACE_MODE EARLY
`timescale 1ns/1ps
module early_w_tb #(
    parameter bit EARLY = 1'b0
);
    localparam int DEPTH = 16;
    logic clk = 0;
    always #3 clk = !clk;
    logic reset_n = 0, calibrated = 0, idle;
    logic awvalid = 0, awready, wvalid = 0, wready;
    logic [63:0] awaddr = 0;
    logic [6:0] awid = 0, bid;
    logic [255:0] wdata = 0;
    logic [31:0] wstrb = 0;
    logic bvalid, bready;
    logic [1:0] bresp;
    logic amm_read, amm_write, amm_ready, amm_readdatavalid = 0;
    logic [6:0] amm_address;
    logic [255:0] amm_writedata, amm_readdata = 0;
    logic [31:0] amm_byteenable;
    logic [6:0] amm_burstcount;

    hawkeye_emif_batch #(.PIPELINE_VERIFY(1'b1), .ACCEPT_W_DURING_FLUSH(EARLY), .MEM_ADDR_WIDTH(7),
                         .RANGE_SIZE(2048), .DEPTH(DEPTH), .READ_WINDOW(8), .INTERLEAVE_READS(1'b1)) dut (
        .arvalid(1'b0), .arready(), .araddr(64'd0), .arlen(8'd0), .arid(7'd0),
        .rvalid(), .rready(1'b1), .rlast(), .rresp(), .rid(), .rdata(), .*
    );

    logic [255:0] memory[128];
    logic [6:0] read_word[128];
    int due[128];
    int cycle = 0, reads = 0, returned = 0, writes = 0, retired = 0, early_count = 0;
    int b_stalls = 0, amm_stalls = 0;
    logic held_b = 0, held_command = 0;
    logic [8:0] saved_b;
    logic [296:0] saved_command;
    wire [296:0] command = {amm_read,amm_write,amm_address,amm_byteenable,amm_write ? amm_writedata : 256'd0};
    assign bready = cycle % 7 >= 3;
    assign amm_ready = cycle % 5 != 2;

    always @(posedge clk) begin
        cycle <= cycle + 1;
        if (reset_n) begin
            if (held_command && command !== saved_command) $fatal(1,"native command changed under stall");
            if (held_b && (!bvalid || {bid,bresp} !== saved_b)) $fatal(1,"B tuple changed under stall");
            held_command <= (amm_read || amm_write) && !amm_ready;
            held_b <= bvalid && !bready;
            saved_command <= command;
            saved_b <= {bid,bresp};
            if (bvalid && !bready) b_stalls <= b_stalls + 1;
            if ((amm_read || amm_write) && !amm_ready) amm_stalls <= amm_stalls + 1;
            if (dut.state == 0 && dut.flush && wvalid && wready) early_count <= early_count + 1;
            if (amm_read && amm_write) $fatal(1,"two native commands selected");
            if ((amm_read || amm_write) && amm_ready) begin
                if (amm_burstcount != 1) $fatal(1,"unexpected native burst length");
                $display("NATIVE %b %h %h %h", amm_write, amm_address, amm_byteenable,
                         amm_write ? amm_writedata : 256'd0);
                if (amm_write) begin
                    writes <= writes + 1;
                    for (int lane = 0; lane < 32; lane++)
                        if (amm_byteenable[lane]) memory[amm_address][lane*8 +: 8] <= amm_writedata[lane*8 +: 8];
                end else begin
                    read_word[reads] <= amm_address;
                    due[reads] <= cycle + 9;
                    reads <= reads + 1;
                end
            end
            amm_readdatavalid <= 0;
            if (returned < reads && cycle == due[returned]) begin
                amm_readdatavalid <= 1;
                amm_readdata <= memory[read_word[returned]] ^ (read_word[returned] == 29 ? 256'd1 : 256'd0);
                returned <= returned + 1;
            end
            if (bvalid && bready) begin
                if (bid != 7'(retired+1) || idle ||
                    bresp != (bid==23 ? 2'd2 : bid==24 ? 2'd3 : 2'd0))
                    $fatal(1, "out-of-order or incorrect B: retired=%d bid=%d response=%b", retired, bid, bresp);
                retired <= retired + 1;
                $display("RETIRED %h %h",bid,bresp);
            end
        end
    end

    task automatic offer(input int word, input int id, input bit address_first, input bit data_first, input bit flush_edge);
        logic pending_aw, pending_w;
        awaddr = 64'(word)*32;
        awid = 7'(id);
        wdata = {8{32'h9100_0a00 | 32'(id)}};
        wstrb = id == 25 ? 32'd0 : id == 21 ? 32'hff00_f00f : 32'hffff_ffff;
        awvalid = address_first;
        wvalid = data_first;
        pending_aw = address_first;
        pending_w = data_first;
        if (flush_edge) begin
            #1;
            if (!dut.flush || dut.state != 0 || awready || wready != EARLY || idle)
                $fatal(1,"flush-edge readiness incorrect ready aw=%b w=%b early=%b",awready,wready,EARLY);
        end
        while (pending_aw || pending_w) begin
            @(posedge clk);
            pending_aw = pending_aw && !awready;
            pending_w = pending_w && !wready;
            @(negedge clk);
            awvalid = pending_aw;
            wvalid = pending_w;
        end
    endtask

    task automatic drain(input int expected);
        while (retired != expected) @(negedge clk);
        if (!idle || reads != returned) $fatal(1,"write ownership or readback did not drain after %d",expected);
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
        for (int index = 0; index < 128; index++) memory[index] = '0;
        repeat (3) @(negedge clk);
        reset_n = 1;
        #1;
        if (awready || wready || idle) $fatal(1,"uncalibrated interface accepted traffic");
        @(negedge clk);
        calibrated = 1;
        for (int index = 0; index < DEPTH; index++) offer(index,index+1,1,1,0);
        wait (dut.count == DEPTH && dut.state == 0 && dut.flush);
        @(negedge clk);
        offer(16,17,1,1,1);
        drain(17);

        offer(18,18,1,1,0);
        wait (dut.collect_wait == 7 && dut.state == 0 && dut.flush);
        @(negedge clk);
        offer(19,19,1,1,1);
        drain(19);

        offer(20,20,1,1,0);
        offer(20,21,1,0,0);
        if (!dut.address_saved || !dut.duplicate_address) $fatal(1,"duplicate AW did not force split");
        offer(20,21,0,1,1);
        drain(21);
        if (memory[20][31:0] !== 32'h91000a15 || memory[20][63:32] !== 32'h91000a14 ||
            memory[20][255:224] !== 32'h91000a15)
            $fatal(1,"same-address W byte mask/order incorrect: %h",memory[20]);

        offer(22,22,0,1,0);
        repeat (4) begin
            if (idle || !dut.data_saved) $fatal(1,"owner drained before a W-first beat got its AW");
            @(negedge clk);
        end
        offer(22,22,1,0,0);
        drain(22);
        offer(29,23,1,1,0);
        offer(64,24,1,1,0);
        offer(27,25,1,1,0);
        drain(25);
        if (reads != 23 || writes != 23 || b_stalls == 0 || amm_stalls == 0 || early_count != (EARLY ? 3 : 0))
            $fatal(1,"incomplete scenarios reads=%d writes=%d early=%d native_stalls=%d b_stalls=%d",
                   reads,writes,early_count,amm_stalls,b_stalls);
        $display("EARLY_W_DRAIN_PASS early=%0d flush_edges=%0d writes=%0d readbacks=%0d b=%0d native_stalls=%0d b_stalls=%0d",
                 EARLY,early_count,writes,reads,retired,amm_stalls,b_stalls);
        $finish;
    end
    initial begin
        #100000;
        $fatal(1,"timeout early=%b count=%d retired=%d",EARLY,dut.count,retired);
    end
endmodule
