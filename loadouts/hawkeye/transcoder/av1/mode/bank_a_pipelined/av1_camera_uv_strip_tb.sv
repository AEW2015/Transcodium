module av1_camera_uv_strip_tb;
    timeunit 1ns;
    timeprecision 1ns;
    localparam logic [21:0] UV_OFFSET = 22'd2073600;
    localparam logic [32:0] Y_BASE = 33'h102800000, UV_BASE = 33'h103100000;
    logic clk = 0, rst = 1;
    logic surface_start_valid, surface_start_ready, surface_finish_valid, surface_finish_ready, surface_error;
    logic [32:0] surface_y, surface_uv;
    logic [1:0] req_valid, req_ready, rsp_valid, rsp_ready, rsp_error;
    logic [1:0][21:0] driven_offset;
    logic [21:0] req_offset[2];
    logic [63:0] rsp_data[2];
    logic arvalid, arready;
    logic [32:0] araddr;
    logic [7:0] arlen;
    logic [6:0] arid, rid;
    logic rvalid, rready, rlast;
    logic [255:0] rdata;
    logic [1:0] rresp;
    int reads = 0, hits = 0;

    assign req_offset[0] = driven_offset[0];
    assign req_offset[1] = driven_offset[1];
    av1_camera_axi_lines dut (.*);

    task automatic tick;
        #2 clk = 1;
        #2 clk = 0;
        #1;
    endtask

    function automatic logic [63:0] word(input logic [32:0] address);
        return 64'h724b69_ac53e12d10 ^ (64'(address) * 64'h17ac5b7);
    endfunction

    task automatic transfer(input logic tile, input logic [21:0] offset, input logic cold);
        logic [32:0] address, line;
        logic [63:0] result;
        address = offset < UV_OFFSET ? surface_y + 33'(offset) : surface_uv + 33'(offset) - 33'(UV_OFFSET);
        line = {address[32:5], 5'b0};
        driven_offset[tile] = offset;
        req_valid[tile] = 1;
        #1;
        if (!req_ready[tile]) $fatal(1, "tile request was blocked");
        tick();
        req_valid = 0;
        for (int i = 0; i < 12 && !arvalid && !rsp_valid[tile]; i++) tick();
        if (arvalid != cold) $fatal(1, "unexpected hit or miss at offset %d", offset);
        if (cold) begin
            if (araddr != line || arid != 2 || arlen != 0)
                $fatal(1, "bad native line descriptor tile %d offset %d: actual %h id %d length %d expected %h",
                       tile, offset, araddr, arid, arlen, line);
            arready = 1;
            tick();
            arready = 0;
            for (int group = 0; group < 4; group++) rdata[group*64 +: 64] = word(line + (33'(group) << 3));
            rvalid = 1;
            #1;
            if (!rready || surface_finish_ready) $fatal(1, "native request did not hold the surface");
            tick();
            rvalid = 0;
            reads++;
        end else hits++;
        result = word(address);
        repeat (3) begin
            if (!rsp_valid[tile] || rsp_data[tile] != result || (|rsp_error) || surface_finish_ready)
                $fatal(1, "invalid or unstable tile response");
            tick();
        end
        rsp_ready[tile] = 1;
        tick();
        rsp_ready = 0;
    endtask

    initial begin
        surface_y = Y_BASE;
        surface_uv = UV_BASE;
        surface_start_valid = 0;
        surface_finish_valid = 0;
        req_valid = 0;
        driven_offset = '0;
        rsp_ready = 0;
        arready = 0;
        rvalid = 0;
        rdata = 0;
        rid = 2;
        rresp = 0;
        rlast = 1;
        tick();
        rst = 0;
        #1;
        if (!surface_start_ready) $fatal(1, "reset did not clear the lease");
        surface_start_valid = 1;
        tick();
        surface_start_valid = 0;
        for (int tile = 0; tile < 2; tile++) begin
            for (int row = 0; row < 16; row++)
                transfer(tile[0], UV_OFFSET + 22'(row * 1920 + tile * 960), 1);
            transfer(tile[0], 22'(tile * 960), 1);
            for (int row = 0; row < 16; row++)
                transfer(tile[0], UV_OFFSET + 22'(row * 1920 + tile * 960 + 24), 0);
            transfer(tile[0], 22'(tile * 960 + 24), 0);
        end
        if (surface_error || !surface_finish_ready || reads != 34 || hits != 34)
            $fatal(1, "strip or final fence changed");
        surface_finish_valid = 1;
        tick();
        surface_finish_valid = 0;
        surface_uv = UV_BASE + 33'h400000;
        surface_start_valid = 1;
        tick();
        surface_start_valid = 0;
        transfer(0, UV_OFFSET, 1);
        if (reads != 35 || surface_error || !surface_finish_ready)
            $fatal(1, "replacement lease retained old UV data");
        $display("AV1_NATIVE_UV_STRIP_PASS native_reads=%0d hits=%0d", reads, hits);
        $finish;
    end
endmodule
