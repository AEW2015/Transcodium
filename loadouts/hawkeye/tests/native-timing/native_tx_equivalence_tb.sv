`timescale 1ns/1ps
module native_tx_equivalence_tb;
    logic clk = 0, reset_n = 0, link_ready, hip_tx_ready;
    logic legacy_valid, legacy_sop, legacy_eop, h2c_valid, c2h_valid, c2h_sop, c2h_eop;
    logic [1:0] legacy_empty, c2h_empty;
    logic [255:0] legacy_tlp, h2c_tlp, c2h_tlp;
    wire legacy_issue, h2c_issue, c2h_issue, hip_tx_valid, hip_tx_sop, hip_tx_eop;
    wire [1:0] hip_tx_empty;
    wire [255:0] hip_tx_tlp;
    wire legacy_issue_ref, h2c_issue_ref, c2h_issue_ref, valid_ref, sop_ref, eop_ref;
    wire [1:0] empty_ref;
    wire [255:0] tlp_ref;
    integer sent [3];
    always #5 clk = !clk;
    hawkeye_dma_native_tx dut (.*);
    original_native_tx reference (
        .clk, .reset_n, .link_ready, .hip_tx_ready,
        .legacy_valid, .legacy_sop, .legacy_eop, .legacy_empty, .legacy_tlp, .legacy_issue(legacy_issue_ref),
        .h2c_valid, .h2c_tlp, .h2c_issue(h2c_issue_ref),
        .c2h_valid, .c2h_sop, .c2h_eop, .c2h_empty, .c2h_tlp, .c2h_issue(c2h_issue_ref),
        .hip_tx_valid(valid_ref), .hip_tx_sop(sop_ref), .hip_tx_eop(eop_ref),
        .hip_tx_empty(empty_ref), .hip_tx_tlp(tlp_ref)
    );

    initial begin
        for (int producer=0; producer<3; producer++) sent[producer]=0;
        repeat (3) @(negedge clk);
        for (int cycle=0; cycle<20000; cycle++) begin
            reset_n = cycle % 193 != 0;
            link_ready = $urandom_range(0,15) != 0;
            hip_tx_ready = $urandom_range(0,4) != 0;
            {legacy_valid,legacy_sop,legacy_eop,legacy_empty} = 5'($urandom);
            {c2h_valid,c2h_sop,c2h_eop,c2h_empty} = 5'($urandom);
            h2c_valid = 1'($urandom);
            for (int lane=0; lane<8; lane++) begin
                legacy_tlp[32*lane +: 32] = $urandom;
                h2c_tlp[32*lane +: 32] = $urandom;
                c2h_tlp[32*lane +: 32] = $urandom;
            end
            #1;
            if ({legacy_issue,h2c_issue,c2h_issue} !== {legacy_issue_ref,h2c_issue_ref,c2h_issue_ref})
                $fatal(1,"issue mismatch at cycle %d",cycle);
            sent[0] += legacy_issue;
            sent[1] += h2c_issue;
            sent[2] += c2h_issue;
            @(posedge clk);
            #1;
            if ({hip_tx_valid,hip_tx_sop,hip_tx_eop,hip_tx_empty,hip_tx_tlp} !==
                {valid_ref,sop_ref,eop_ref,empty_ref,tlp_ref})
                $fatal(1,"transmit mismatch at cycle %d",cycle);
            @(negedge clk);
        end
        if (sent[0]<100 || sent[1]<100 || sent[2]<100) $fatal(1,"insufficient coverage");
        $display("NATIVE_TX_EQUIVALENT cycles=20000 legacy=%0d h2c=%0d c2h=%0d",sent[0],sent[1],sent[2]);
        $finish;
    end
endmodule
