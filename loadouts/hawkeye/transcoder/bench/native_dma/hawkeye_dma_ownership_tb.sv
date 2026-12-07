`timescale 1ns/1ps
module hawkeye_dma_ownership_tb;
    import hawkeye_frame_pkg::*;
    logic core_clk = 0, control_clk = 0;
    always #2 core_clk = !core_clk;
    always #4 control_clk = !control_clk;
    logic reset_n = 0, legacy_idle = 1;
    logic h2c_reserve = 0, h2c_bank = 0, h2c_slot = 0, h2c_release = 0;
    logic h2c_granted, h2c_released;
    logic c2h_reserve = 0, c2h_bank = 1, c2h_release = 0;
    frame_tag_t c2h_tag = '0;
    logic c2h_granted, c2h_released;
    logic [31:0] c2h_length;
    logic control_idle = 1, control_request_valid = 0, isolated = 0;
    logic [1:0] upload_available = 2'b11, lease_valid = 0;
    logic [1:0][31:0] lease_length = 0;
    logic [1:0][$bits(frame_tag_t)-1:0] lease_tag = '0;
    logic [1:0] bulk_block;

    hawkeye_dma_ownership dut (.*);

    initial begin
        repeat (4) @(negedge core_clk);
        reset_n = 1;
        repeat (4) @(negedge core_clk);
        control_request_valid = 1;
        h2c_reserve = 1;
        repeat (20) begin
            @(negedge core_clk);
            if (bulk_block != 0 || h2c_granted)
                $fatal(1, "DMA bypassed an already presented PIO request");
        end
        control_request_valid = 0;
        wait (bulk_block == 2'b01);
        @(negedge core_clk);
        // A different command reused the input pins after the first request
        // expired, while the cross-clock success was still returning.
        h2c_bank = 1;
        while (bulk_block == 2'b01) begin
            @(negedge core_clk);
            if (h2c_granted) $fatal(1, "late grant bound to the wrong bank");
        end
        wait (h2c_granted);
        if (bulk_block != 2'b10) $fatal(1, "new request missed its own bank");
        @(posedge core_clk);
        @(negedge core_clk);
        h2c_reserve = 0;
        h2c_release = 1;
        wait (h2c_released);
        @(posedge core_clk);
        @(negedge core_clk);
        h2c_release = 0;

        lease_valid = 2'b10;
        lease_tag[1] = {32'd15, 32'd5, 32'd12};
        lease_length[1] = 1965;
        c2h_tag = {32'd15, 32'd4, 32'd12};
        c2h_reserve = 1;
        repeat (20) begin
            @(negedge core_clk);
            if (bulk_block != 0 || c2h_granted) $fatal(1, "stale C2H lease admitted");
        end
        c2h_tag = lease_tag[1];
        wait (c2h_granted);
        if (c2h_length != 1965 || bulk_block != 2'b10) $fatal(1, "C2H lease details changed");
        @(posedge core_clk);
        @(negedge core_clk);
        c2h_reserve = 0;
        h2c_bank = 0;
        h2c_reserve = 1;
        repeat (20) begin
            @(negedge core_clk);
            if (h2c_granted || bulk_block != 2'b10)
                $fatal(1, "contender stole live C2H ownership");
        end
        c2h_release = 1;
        wait (c2h_released);
        @(posedge core_clk);
        @(negedge core_clk);
        c2h_release = 0;
        wait (h2c_granted);
        if (bulk_block != 2'b01) $fatal(1, "blocked contender did not progress after release");
        $display("HAWKEYE_DMA_OWNERSHIP_PASS PIO collision, late grant cancellation, exact C2H lease, queued contender");
        $finish;
    end
    initial begin
        #10000;
        $fatal(1, "DMA ownership regression watchdog");
    end
endmodule
