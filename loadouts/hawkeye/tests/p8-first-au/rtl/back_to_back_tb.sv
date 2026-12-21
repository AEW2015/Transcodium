`timescale 1ns/1ps
module back_to_back_tb #(
    parameter int OBSERVER_STAGES = 0
);
    logic clk = 0;
    always #2.5 clk = ~clk;
    logic reset_n = 0;
    logic awvalid = 0, awready, wvalid = 0, wready, bvalid;
    logic [63:0] awaddr;
    logic [255:0] wdata;
    logic [31:0] wstrb;
    logic [1:0] bresp;
    logic [6:0] bid;
    logic amm_read, amm_write;
    logic [24:0] amm_address;
    logic [255:0] amm_writedata;
    logic [31:0] amm_byteenable;
    logic [6:0] amm_burstcount;
    logic [255:0] memory[2];
    logic [2:0] valid_return = 0;
    logic [2:0][255:0] read_line;
    int cycle, raw_count, observed_count, writes, fences;
    int raw_cycles[2];
    logic [31:0] word0 = 32'h01000000;
    logic [31:0] word1 = 32'h40010000;
    logic [31:0] expected_keep[2] = '{32'hf, 32'hf00};

    hawkeye_emif_batch #(.DEPTH(8), .READ_WINDOW(16), .INTERLEAVE_READS(1), .FIRST_AU_TRACE(1)) batch (
        .clk, .reset_n, .calibrated(reset_n), .idle(), .awvalid, .awready, .awaddr, .awid(7'h7f),
        .wvalid, .wready, .wdata, .wstrb, .bvalid, .bready(1'b1), .bresp, .bid,
        .arvalid(1'b0), .arready(), .araddr(64'd0), .arlen(8'd0), .arid(7'd0),
        .rvalid(), .rready(1'b0), .rlast(), .rresp(), .rid(), .rdata(),
        .amm_read, .amm_write, .amm_address, .amm_writedata, .amm_readdata(read_line[2]),
        .amm_byteenable, .amm_burstcount, .amm_ready(1'b1), .amm_readdatavalid(valid_return[2])
    );

    always @(posedge clk) begin
        cycle <= cycle + 1;
        if (!reset_n) begin
            raw_count <= 0;
            observed_count <= 0;
            writes <= 0;
            fences <= 0;
            valid_return <= 0;
        end else begin
            valid_return <= {valid_return[1:0], amm_read};
            read_line[2:1] <= read_line[1:0];
            if (amm_read || amm_write) begin
                if (amm_address > 1 || amm_burstcount != 1) $fatal(1, "unexpected native command");
                if (amm_read) read_line[0] <= memory[amm_address[0]];
            end
            if (amm_write) begin
                if (writes >= 2 || int'(amm_address) != writes || amm_byteenable != expected_keep[writes])
                    $fatal(1, "native write order or mask changed");
                for (int byte_lane = 0; byte_lane < 32; byte_lane++)
                    if (amm_byteenable[byte_lane])
                        memory[amm_address[0]][8*byte_lane +: 8] <= amm_writedata[8*byte_lane +: 8];
                writes <= writes + 1;
            end
            if (batch.verify_return && batch.verify_head < batch.verify_tail) begin
                if (raw_count >= 2 || (raw_count == 1 && cycle != raw_cycles[0] + 1))
                    $fatal(1, "expected two accepted verify events on adjacent cycles");
                raw_cycles[raw_count] <= cycle;
                raw_count <= raw_count + 1;
            end
            if (batch.first_au_trace.observation.candidate_q) begin
                if (observed_count >= 2 || raw_count <= observed_count ||
                    cycle != raw_cycles[observed_count] + OBSERVER_STAGES + 1)
                    $fatal(1, "monitor data and accepted verification lost their measured delay");
                if (int'(batch.first_au_trace.observation.offset_q) != 32*observed_count ||
                    batch.first_au_trace.observation.keep_q != expected_keep[observed_count] ||
                    batch.first_au_trace.observation.read_q !=
                        (observed_count == 0 ? {224'd0, word0} : {160'd0, word1, 64'd0}) ||
                    batch.first_au_trace.observation.verify_metadata_q[6:0] != 7'h7f ||
                    batch.first_au_trace.observation.verify_metadata_q[9:7] != 3'(observed_count))
                    $fatal(1, "back-to-back observed offset/mask/data/metadata crossed");
                $display("OBSERVER_EVENT ordinal=%0d cycle=%0d offset=%0d keep=%08x metadata=%08x data=%064x",
                         observed_count, cycle, batch.first_au_trace.observation.offset_q,
                         batch.first_au_trace.observation.keep_q, batch.first_au_trace.observation.verify_metadata_q,
                         batch.first_au_trace.observation.read_q);
                observed_count <= observed_count + 1;
            end
            if (bvalid) begin
                if (bresp != 0 || bid != 7'h7f) $fatal(1, "unexpected functional B response");
                fences <= fences + 1;
                $display("FUNCTIONAL_FENCE ordinal=%0d cycle=%0d", fences, cycle);
            end
        end
    end

    task automatic issue(input logic [63:0] address, input logic [31:0] mask, input logic [255:0] data);
        @(negedge clk);
        awaddr = address;
        wdata = data;
        wstrb = mask;
        awvalid = 1;
        wvalid = 1;
        do @(posedge clk); while (!(awready && wready));
        @(negedge clk);
        awvalid = 0;
        wvalid = 0;
    endtask

    initial begin
        memory[0] = '0;
        memory[1] = '0;
        repeat (5) @(negedge clk);
        reset_n = 1;
        issue(0, 32'hf, {224'd0,word0});
        issue(32, 32'hf00, {160'd0,word1,64'd0});
        wait (fences == 2 && observed_count == 2);
        repeat (4) @(negedge clk);
        if (writes != 2 || raw_count != 2 || batch.first_au_trace.csr[45] !== 32'hc8000001 ||
            batch.first_au_trace.csr[46] !== 32'h20 ||
            batch.first_au_trace.csr[47] !== 32'hf00 || batch.first_au_trace.csr[48] !== 32'hf0)
            $fatal(1, "the second consecutive verification must retain the exact first-invalid record");
        $display("P8_OBSERVER_ADJACENT_PASS stages=%0d", OBSERVER_STAGES);
        $finish;
    end
    initial begin
        #10000;
        $fatal(1, "consecutive verification watchdog");
    end
endmodule
