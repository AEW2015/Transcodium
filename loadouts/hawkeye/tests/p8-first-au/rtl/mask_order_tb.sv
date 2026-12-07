`timescale 1ns/1ps
module mask_order_tb;
    logic clk = 0;
    always #2.5 clk = !clk;
    logic rst = 1, verified_write = 0, codec_began = 0;
    logic [63:0] offset;
    logic [31:0] keep, verify_metadata;
    logic [255:0] readback;
    logic [49:0][31:0] csr;

    p8_stored_au_trace trace (.clk, .rst, .verified_write, .codec_began,
                             .offset, .keep, .readback, .verify_metadata, .csr);

    task automatic offer(input int address, input logic [31:0] mask, input logic [31:0] metadata);
        @(negedge clk);
        verified_write = 1;
        offset = 64'(address);
        keep = mask;
        verify_metadata = metadata;
        readback = {8{metadata}};
    endtask

    initial begin
        repeat (4) @(negedge clk);
        rst = 0;
        for (int ordinal = 0; ordinal < 9; ordinal++)
            offer((ordinal / 8) * 32, 32'hf << (4 * (ordinal % 8)), 32'hdc04007f + 32'(ordinal*128));
        // First invalid is the tenth adjacent event. The next event has an
        // independently wrong address and must not overwrite the first.
        offer(32, 32'hf, 32'hdc04447f);
        offer(64, 32'hf0, 32'hdc0444ff);
        offer(32, 32'hf0, 32'hdc04457f);
        @(negedge clk);
        verified_write = 0;
        codec_began = 1;
        @(negedge clk);
        codec_began = 0;
        repeat (7) @(negedge clk);
        if (csr[41] !== 32'ha0000009 || csr[45] !== 32'hc8000009 ||
            csr[46] !== {10'd0, 11'd32, 11'd32} || csr[47] !== 32'hf || csr[48] !== 32'hf0 ||
            csr[49] !== 32'hdc04447f)
            $fatal(1, "consecutive legal masks or first invalid ordering changed");
        for (int word = 0; word < 50; word++)
            $display("P8_MASK_ORDER_CSR %0d %08x", word, csr[word]);
        $display("P8_MASK_ORDER_PASS legal_adjacent=9 first_fault_index=9 later_events=2");
        $finish;
    end

    initial begin
        #5000;
        $fatal(1, "mask predecode test timed out");
    end
endmodule
