`timescale 1ns/1ps
module response_cut_tx_tb;
    logic clk = 0, reset_n = 0, link_ready = 1, hip_tx_ready = 1;
    logic legacy_valid = 0, legacy_sop = 1, legacy_eop = 1, legacy_issue;
    logic [1:0] legacy_empty = 1, c2h_empty = 2, hip_tx_empty;
    logic [255:0] legacy_tlp = 256'ha1, h2c_tlp = 256'hb2, c2h_tlp = 256'hc3, hip_tx_tlp;
    logic h2c_valid = 0, h2c_offer = 0, h2c_issue;
    logic c2h_valid = 0, c2h_offer = 0, c2h_sop = 1, c2h_eop = 0, c2h_issue;
    logic hip_tx_valid, hip_tx_sop, hip_tx_eop;
    int matched = 0, held = 0;

    always #2 clk = !clk;
    hawkeye_dma_native_tx dut (.*);

    task automatic expect_beat(input logic [2:0] owner, input logic [255:0] payload = 0,
                               input logic sop = 0, eop = 0, input logic [1:0] empty = 0);
        #1;
        if ({legacy_issue,h2c_issue,c2h_issue} != owner)
            $fatal(1, "owner qualification changed before issue");
        @(posedge clk);
        @(negedge clk);
        if (hip_tx_valid != (owner != 0))
            $fatal(1, "unsafe or missed Hard IP TX issue");
        if (owner != 0) begin
            if (hip_tx_tlp != payload || {hip_tx_sop,hip_tx_eop,hip_tx_empty} != {sop,eop,empty})
                $fatal(1, "valid TX metadata or payload changed");
            matched++;
        end else held++;
    endtask

    initial begin
        repeat (2) @(negedge clk);
        reset_n = 1;
        h2c_offer = 1;
        h2c_valid = 0;
        c2h_offer = 1;
        c2h_valid = 1;
        expect_beat(0);
        // A conflicting raw H2C offer disappears after its producer aborts.
        expect_beat(0);
        h2c_offer = 0;
        expect_beat(1, c2h_tlp, 1, 0, c2h_empty);
        c2h_sop = 0;
        c2h_eop = 1;
        c2h_tlp = 256'hd4;
        h2c_offer = 1;
        h2c_valid = 1;
        c2h_valid = 0;
        expect_beat(0);
        c2h_valid = 1;
        expect_beat(1, c2h_tlp, 0, 1, c2h_empty);
        c2h_offer = 0;
        c2h_valid = 0;
        legacy_valid = 1;
        expect_beat(4, legacy_tlp, 1, 1, legacy_empty);
        legacy_valid = 0;
        link_ready = 0;
        expect_beat(0);
        link_ready = 1;
        hip_tx_ready = 0;
        expect_beat(2, h2c_tlp, 1, 1, 2);
        expect_beat(0);
        hip_tx_ready = 1;
        expect_beat(0);
        expect_beat(2, h2c_tlp, 1, 1, 2);
        if (matched != 5 || held != 6) $fatal(1, "TX regression coverage differs");
        $display("P4_RESPONSE_CUT_TX_PASS issued=%0d stalled=%0d", matched, held);
        $finish;
    end
    initial begin
        #1000;
        $fatal(1, "TX directed regression timed out");
    end
endmodule
