module test_au4_l0_grid_admission;
    logic sub_retire, sub_error, unweighted, single_active_l0, single_active_l1;
    logic [15:0] sub_types, sub_widths, sub_heights;
    logic [11:0] sub_counts, sub_modes;
    logic grid_start, grid_uses_l0;

    avc_cabac_b_single_list_grid_admission dut (.*);

    task automatic check(input logic expected_start, expected_l0, input string condition);
        #1;
        if (grid_start !== expected_start || (grid_start && grid_uses_l0) !== expected_l0)
            $fatal(1, "B grid admission differs for %s", condition);
    endtask

    initial begin
        {sub_retire, sub_error, unweighted, single_active_l0, single_active_l1} = 5'b10111;
        sub_types = 16'h1111;
        sub_modes = 12'h249;
        sub_widths = 16'h8888;
        sub_heights = 16'h8888;
        sub_counts = 12'h249;
        check(1, 1, "original Sony VCL4 L0 grid");
        single_active_l0 = 0;
        check(0, 0, "L0 grid with unsupported L0 reference count");

        sub_types = 16'h2222;
        sub_modes = 12'h492;
        check(1, 0, "existing L1 grid");
        single_active_l0 = 1;
        check(1, 0, "existing L1 grid when both lists have a valid head");
        single_active_l1 = 0;
        check(0, 0, "L1 grid with unsupported L1 reference count");

        single_active_l1 = 1;
        sub_types = 16'h2221;
        check(0, 0, "mixed-list grid");
        sub_types = 16'h1111;
        sub_modes = 12'h249;
        sub_widths = 16'h8884;
        check(0, 0, "subdivided grid");
        sub_widths = 16'h8888;
        sub_heights = 16'h8884;
        check(0, 0, "short grid partition");
        sub_heights = 16'h8888;
        sub_counts = 12'h24a;
        check(0, 0, "multiple subpartitions per reference");
        sub_counts = 12'h249;
        sub_retire = 0;
        check(0, 0, "unretired subtype");
        sub_retire = 1;
        sub_error = 1;
        check(0, 0, "subtype decode error");
        sub_error = 0;
        unweighted = 0;
        check(0, 0, "weighted reference");
        $display("12 B grid admission cases passed");
        $finish;
    end
endmodule
