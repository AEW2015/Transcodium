`timescale 1ns/1ps

module store_tb;
    parameter int WORDS = 22*2048;
    parameter int EXPECTED = 0;
    logic clk=0, reset=1, clear=0, key=1, save=0, take=0;
    always #1 clk = !clk;
    logic [279:0] save_levels;
    logic [7:0] save_dc, save_u, save_v;
    wire busy, valid, overflow;
    wire [279:0] levels;
    wire [7:0] dc, u, v;
    wire [303:0] result = {dc,u,v,levels};
    anchor_store #(.WORDS(WORDS)) dut (.*);

    logic [303:0] records [0:8159];
    localparam int DEPTH = (WORDS*16+17)/18;
    logic [17:0] image [0:DEPTH-1];

    task automatic commit(input bit next_key);
        clear = 1;
        @(negedge clk);
        if (overflow || valid) $fatal(1,"clear failed");
        clear = 0;
        key = next_key;
    endtask

    task automatic write_record(input logic [303:0] data);
        int clocks;
        {save_dc,save_u,save_v,save_levels} = data;
        save = 1;
        @(negedge clk);
        save = 0;
        {save_dc,save_u,save_v,save_levels} = 'x;
        clocks = 0;
        while (busy) begin
            @(negedge clk);
            clocks++;
            if (clocks > 32) $fatal(1,"late save");
        end
        if (!overflow && clocks < 30) $fatal(1,"early save");
    endtask

    task automatic read_record(input logic [303:0] data, input int n);
        int clocks;
        clocks = 0;
        while (!valid) begin
            @(negedge clk);
            clocks++;
            if (clocks > 33) $fatal(1,"late read");
        end
        if (clocks != (n == 0 ? 33 : 30)) $fatal(1,"bad read latency %0d",clocks);
        repeat (n%5) begin
            if (!valid || result !== data) $fatal(1,"stalled data changed at %0d",n);
            @(negedge clk);
        end
        if (result !== data || overflow) $fatal(1,"record mismatch at %0d",n);
        take = 1;
        @(negedge clk);
        take = 0;
    endtask

    logic check_memory = 0;
    for (genvar b=0; b<(DEPTH+4095)/4096; b++) begin : check_banks
        always @(posedge check_memory) begin
            for (int i=b*4096; i<(b+1)*4096 && i<EXPECTED; i++)
                if (dut.banks[b].memory[i%4096] !== image[i])
                    $fatal(1,"packed word %0d differs",i);
        end
    end

    initial begin
        repeat (2) @(negedge clk);
        reset = 0;
        if (WORDS == 4) begin
            // 24 header + six 3-bit +/-1 codes + 22 zeroes = exactly 64.
            records[0] = {24'h285a84,220'b0,{6{10'd1}}};
            write_record(records[0]);
            if (overflow) $fatal(1,"exact fit rejected");
            commit(0);
            read_record(records[0],0);
            commit(1);
            write_record(records[0] | (304'b1 << 60)); // two extra bits
            if (!overflow) $fatal(1,"missed partial word overflow");
            write_record(0);
            if (!overflow) $fatal(1,"overflow did not stick");
            commit(0);
            repeat (50) @(negedge clk);
            if (valid) $fatal(1,"read overflowed key");
            commit(1);
            write_record(0);
            write_record(0);
            if (!overflow) $fatal(1,"missed full word overflow");
            commit(1);
            write_record(0);
            commit(0);
            read_record(0,0);
            $display("ANCHOR_STORE_LIMIT_PASS exact=64 overflow=66 recovery=1");
        end else begin
            $readmemh("records.hex",records);
            $readmemh("memory.hex",image,0,EXPECTED-1);
            for (int i=0;i<8160;i++) write_record(records[i]);
            if (overflow || dut.addr + (dut.offset != 0) != EXPECTED)
                $fatal(1,"packed size mismatch");
            check_memory = 1;
            commit(0);
            repeat (2) begin
                for (int i=0;i<8160;i++) read_record(records[i],i);
                repeat (40) @(negedge clk);
                if (valid) $fatal(1,"extra block");
                commit(0);
            end
            repeat (36) @(negedge clk);
            commit(0); // rewind without accepting a staged block
            read_record(records[0],0);
            reset = 1;
            repeat (2) @(negedge clk);
            reset = 0;
            repeat (40) @(negedge clk);
            if (valid) $fatal(1,"stale cache after reset");
            $display("ANCHOR_STORE_PASS blocks=8160 replays=2 levels=1024 words=%0d", EXPECTED);
        end
        $finish;
    end
endmodule
