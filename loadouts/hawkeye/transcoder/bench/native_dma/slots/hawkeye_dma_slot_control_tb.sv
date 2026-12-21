`timescale 1ns/1ps
module hawkeye_dma_slot_control_tb #(
    parameter int CORE_HALF = 2,
    parameter int CONTROL_HALF = 7,
    parameter int CONTROL_PHASE = 1
);
    import hawkeye_frame_pkg::*;
    localparam frame_tag_t LEASE = {32'h118, 32'h222, 32'h44};
    logic core_clk = 0, control_clk = 0, reset_n = 0;
    always #(CORE_HALF) core_clk = !core_clk;
    initial begin
        #(CONTROL_PHASE);
        forever #(CONTROL_HALF) control_clk = !control_clk;
    end

    logic legacy_idle = 0, acquire_enable = 1, isolated = 0;
    logic h2c_reserve = 0, h2c_bank = 0, h2c_slot = 1;
    logic [31:0] h2c_length = 27;
    logic h2c_release = 0, h2c_release_ok = 0, h2c_granted, h2c_released;
    logic c2h_reserve = 0, c2h_bank = 0;
    frame_tag_t c2h_tag = LEASE;
    logic c2h_release = 0, c2h_release_ok = 0, c2h_granted, c2h_released, c2h_slot;
    logic [31:0] c2h_length;
    logic core_idle, core_fault, control_dma_idle;
    logic [1:0] active_banks = 2'b01, lease_valid = 0;
    logic [31:0] control_persona_epoch = 32'h118;
    logic [1:0][31:0] control_stream_epoch = {32'd0, 32'h222};
    logic [3:0] input_slot_free = 4'b0011;
    logic [1:0][31:0] lease_length = {32'd0, 32'd913};
    logic [1:0][95:0] lease_tag = {96'd0, LEASE};
    logic host_release = 0, host_release_bank = 0, host_release_accepted;
    frame_tag_t host_release_tag = LEASE;
    logic upload_publish;
    logic [1:0] upload_publish_target;
    logic [31:0] upload_publish_bytes;
    logic [3:0] input_tainted, dma_slot_block;
    logic [1:0] capture_claim;
    int uploads = 0;

    hawkeye_dma_slot_control dut (.*);

    task automatic wait_both(input int waits);
        fork
            begin repeat (waits) @(negedge core_clk); end
            begin repeat (waits) @(negedge control_clk); end
        join
    endtask

    task automatic accept_h2c;
        wait (h2c_granted);
        @(posedge core_clk);
        @(negedge core_clk);
        h2c_reserve = 0;
    endtask

    task automatic accept_c2h(input bit expected_slot, input logic [31:0] expected_length);
        wait (c2h_granted);
        @(posedge core_clk);
        if (!c2h_granted || c2h_slot != expected_slot || c2h_length != expected_length)
            $fatal(1, "C2H grant details torn across clocks, slot=%0d length=%0d", c2h_slot, c2h_length);
        @(negedge core_clk);
        c2h_reserve = 0;
    endtask

    task automatic return_h2c(input bit success);
        @(negedge core_clk);
        h2c_release_ok = success;
        h2c_release = 1;
        wait (h2c_released);
        @(posedge core_clk);
        @(negedge core_clk);
        h2c_release = 0;
    endtask

    task automatic return_c2h(input bit success);
        @(negedge core_clk);
        c2h_release_ok = success;
        c2h_release = 1;
        wait (c2h_released);
        @(posedge core_clk);
        @(negedge core_clk);
        c2h_release = 0;
    endtask

    task automatic release_probe(input frame_tag_t tag, input bit expected);
        @(negedge control_clk);
        host_release_tag = tag;
        host_release = 1;
        #0.1;
        if (host_release_accepted != expected) $fatal(1, "wrong host release decision");
        @(negedge control_clk);
        host_release = 0;
    endtask

    task automatic refuse_c2h(input frame_tag_t tag);
        @(negedge core_clk);
        c2h_tag = tag;
        c2h_reserve = 1;
        repeat (4) begin
            wait_both(5);
            if (c2h_granted || dma_slot_block[0]) $fatal(1, "wrong C2H generation, epoch or sequence admitted");
        end
        @(negedge core_clk);
        c2h_reserve = 0;
        wait_both(8);
    endtask

    always @(posedge control_clk) begin
        if (reset_n && upload_publish) begin
            if (upload_publish_target != 1 || upload_publish_bytes != 27)
                $fatal(1, "upload slot or length torn across clocks");
            uploads <= uploads + 1;
        end
    end

    initial begin
        wait_both(4);
        #0.3;
        reset_n = 1;
        wait_both(5);

        // PCIe legacy traffic and an already offered control transaction
        // must prevent new reservations in their own respective domains.
        @(negedge core_clk);
        h2c_reserve = 1;
        wait_both(8);
        if (dma_slot_block || h2c_granted) $fatal(1, "legacy DMA interlock bypassed");
        @(negedge control_clk);
        acquire_enable = 0;
        @(negedge core_clk);
        legacy_idle = 1;
        wait_both(12);
        if (dma_slot_block || h2c_granted) $fatal(1, "PIO/control interlock bypassed");
        @(negedge control_clk);
        acquire_enable = 1;

        // Withdraw for one sampled PCIe cycle after control grant, then
        // re-present exactly the same fields before the grant comes back.
        wait (dma_slot_block[1]);
        @(negedge core_clk);
        h2c_reserve = 0;
        @(negedge core_clk);
        h2c_reserve = 1;
        while (dma_slot_block[1]) begin
            @(negedge core_clk);
            if (h2c_granted && dma_slot_block[1]) $fatal(1, "expired grant attached to identical new request");
        end
        if (uploads != 0) $fatal(1, "late cancelled acquisition was published");
        accept_h2c();
        wait_both(9);
        if (!dma_slot_block[1] || control_dma_idle || core_idle) $fatal(1, "missing finish released a held slot");
        return_h2c(0);
        if (dma_slot_block || input_tainted != 4'b0010 || uploads)
            $fatal(1, "known H2C failure published an input or left a reservation");

        @(negedge control_clk);
        lease_valid[0] = 1;
        refuse_c2h(LEASE ^ (96'd1 << 64));
        refuse_c2h(LEASE ^ (96'd1 << 32));
        refuse_c2h(LEASE ^ 96'd2);

        @(negedge core_clk);
        h2c_reserve = 1;
        c2h_reserve = 1;
        c2h_tag = LEASE;
        fork
            accept_h2c();
            accept_c2h(0, 913);
        join
        if (dma_slot_block != 4'b0011) $fatal(1, "independent directions could not hold opposite slots");
        release_probe(LEASE, 0);

        @(negedge core_clk);
        h2c_length = 28;
        h2c_release_ok = 1;
        h2c_release = 1;
        c2h_tag = LEASE ^ 96'd2;
        c2h_release_ok = 1;
        c2h_release = 1;
        wait_both(10);
        if (h2c_released || c2h_released || dma_slot_block != 4'b0011 || uploads)
            $fatal(1, "wrong extent or tag released a held transaction");
        @(negedge core_clk);
        h2c_release = 0;
        c2h_release = 0;
        h2c_length = 27;
        c2h_tag = LEASE;
        fork
            return_h2c(1);
            return_c2h(1);
        join
        if (dma_slot_block || input_tainted || uploads != 1) $fatal(1, "clean finishes did not retire exactly once");
        release_probe(LEASE ^ (96'd1 << 64), 0);
        release_probe(LEASE ^ (96'd1 << 32), 0);
        release_probe(LEASE ^ 96'd2, 0);
        release_probe(LEASE, 1);
        release_probe(LEASE, 0);

        // Even a matching raw lease becomes stale if the control epoch
        // changes. A fence from an earlier H2C epoch may drain but may
        // not make bytes available to the new persona.
        @(negedge core_clk);
        h2c_reserve = 1;
        accept_h2c();
        @(negedge control_clk);
        control_persona_epoch = control_persona_epoch + 1;
        refuse_c2h(LEASE);
        return_h2c(1);
        if (dma_slot_block || input_tainted != 4'b0010 || uploads != 1)
            $fatal(1, "old H2C epoch data became visible after switch");
        @(negedge control_clk);
        lease_tag[0] = LEASE + (96'd1 << 64);
        @(negedge core_clk);
        c2h_tag = lease_tag[0];
        c2h_reserve = 1;
        accept_c2h(0, 913);
        @(negedge control_clk);
        control_stream_epoch[0] = control_stream_epoch[0] + 1;
        return_c2h(1);
        release_probe(c2h_tag, 0);
        if (dma_slot_block) $fatal(1, "known old-epoch capture did not safely drain");

        @(negedge control_clk);
        lease_tag[0] = {control_persona_epoch, control_stream_epoch[0], 32'h45};
        lease_length[0] = 32'h0001_0000;
        @(negedge core_clk);
        c2h_tag = lease_tag[0];
        c2h_reserve = 1;
        accept_c2h(1, 32'h0001_0000);
        if (dma_slot_block != 4'b0010) $fatal(1, "odd C2H output did not protect its slot");
        return_c2h(0);
        release_probe(c2h_tag, 0);
        if (dma_slot_block) $fatal(1, "fenced C2H abort retained a transport hold");
        @(negedge control_clk);
        lease_valid = 0;

        // Changing a pinned finish after it crossed can't authorize the
        // replacement identity. Keep the source faulted until reset.
        @(negedge core_clk);
        h2c_reserve = 1;
        accept_h2c();
        @(negedge core_clk);
        h2c_release = 1;
        h2c_release_ok = 0;
        wait (dut.ctrl_h2c_finish);
        @(negedge core_clk);
        h2c_length = 28;
        wait (core_fault);
        if (h2c_released || core_idle || uploads != 1) $fatal(1, "finish identity substitution was acknowledged");

        #0.7;
        reset_n = 0;
        h2c_release = 0;
        h2c_length = 27;
        wait_both(4);
        #0.3;
        reset_n = 1;
        wait_both(6);
        if (!core_idle || !control_dma_idle || core_fault || dma_slot_block)
            $fatal(1, "coordinated reset did not clear the old transaction");

        // Reset again while a fresh grant is crossing, before PCIe could
        // have received it. A new command with the same fields then works.
        @(negedge core_clk);
        h2c_reserve = 1;
        wait (dma_slot_block[1]);
        #0.3;
        reset_n = 0;
        h2c_reserve = 0;
        wait_both(4);
        #0.7;
        reset_n = 1;
        wait_both(8);
        if (!core_idle || !control_dma_idle || core_fault || dma_slot_block || h2c_granted || c2h_granted)
            $fatal(1, "stale cross-clock grant survived common reset");
        @(negedge core_clk);
        h2c_reserve = 1;
        accept_h2c();
        return_h2c(1);
        if (uploads != 2 || dma_slot_block || input_tainted || core_fault)
            $fatal(1, "new fenced upload failed after coordinated recovery");
        $display("HAWKEYE_DMA_SLOT_CDC_PASS core_half=%0d control_half=%0d phase=%0d cancel, epochs, exact release and recovery",
                 CORE_HALF, CONTROL_HALF, CONTROL_PHASE);
        $finish;
    end

    initial begin
        #20000;
        $fatal(1, "slot control CDC model watchdog");
    end
endmodule
