`timescale 1ns/1ps

module av1_windowed_word_ddr_tb;
    localparam logic [63:0] SOURCE = 64'h84000000, LAST = 64'h84400000, RECON = 64'h84800000;
    localparam int Y_PITCH = 2048, C_PITCH = 1024;
    localparam int Y_BYTES = Y_PITCH * 1088, C_BYTES = C_PITCH * 544;
    localparam int LEFT = 896, RIGHT = 1024, EVICTOR = 768, BOTTOM = 1024;
    localparam int RESET_X = 1664;
    logic clk = 0, memory_clk = 0, reset = 1, soft_reset = 0;
    always #2.5 clk = !clk;
    always #1.75 memory_clk = !memory_clk;

    logic soft_reset_done, write_ready, write_idle, memory_error;
    logic write_valid = 0, write_flush = 0, read_invalidate = 0, frame_done = 0;
    logic read_valid = 0, response_ready = 0, read_ready, response_valid, response_error;
    logic [63:0] write_address, read_address;
    logic [31:0] write_word, response_word;
    logic [127:0] response_source_pixels, response_reference_pixels;
    logic [63:0] source_base = SOURCE, reference_base = LAST, reconstruction_base = RECON;
    logic reference_valid = 1;
    logic arvalid, arready, rvalid, rready, rlast;
    logic awvalid, awready, wvalid, wready, wlast, bvalid, bready;
    logic [63:0] araddr, awaddr;
    logic [7:0] arlen, awlen;
    logic [255:0] rdata, wdata;
    logic [31:0] wstrb;

    av1_windowed_word_ddr #(.PACKED_ROWS(1)) dut (.rresp(2'b00), .bresp(2'b00), .*);

    wire [1:0] arready_bus, rvalid_bus, rlast_bus, awready_bus, wready_bus, bvalid_bus;
    wire [1:0][255:0] rdata_bus;
    assign {arready, rvalid, rlast, awready, wready, bvalid} =
        {arready_bus[1], rvalid_bus[1], rlast_bus[1], awready_bus[1], wready_bus[1], bvalid_bus[1]};
    assign rdata = rdata_bus[1];
    int frame_read_beats, frame_write_beats;
    queued_shared_ddr_model #(.FRAME_BASE(SOURCE), .PACKET_BYTES(32),
        .FRAME_WRITE_BURST_BEATS(4), .FRAME_READ_CREDITS(4)) ddr (
        .reset, .memory_clk, .client_clk({clk, clk}),
        .arvalid({arvalid, 1'b0}), .arready(arready_bus), .araddr({araddr, 64'd0}), .arlen({arlen, 8'd0}),
        .rvalid(rvalid_bus), .rready({rready, 1'b0}), .rdata(rdata_bus), .rlast(rlast_bus),
        .awvalid({awvalid, 1'b0}), .awready(awready_bus), .awaddr({awaddr, 64'd0}), .awlen({awlen, 8'd0}),
        .wvalid({wvalid, 1'b0}), .wready(wready_bus), .wdata({wdata, 256'd0}),
        .wstrb({wstrb, 32'd0}), .wlast({wlast, 1'b0}),
        .bvalid(bvalid_bus), .bready({bready, 1'b0}),
        .reserved_slots(), .contested_slots(), .mixed_client_slots(),
        .packet_read_beats(), .packet_write_beats(), .frame_read_beats, .frame_write_beats
    );

    function automatic logic [63:0] address(input logic [63:0] base, input int plane, x, y);
        if (plane == 0) return base + 64'(y * Y_PITCH + x);
        return base + 64'(Y_BYTES + (plane-1) * C_BYTES + y * C_PITCH + x);
    endfunction

    function automatic int memory_index(input logic [63:0] addr);
        return 1 + int'((addr - SOURCE) >> 5);
    endfunction

    function automatic logic [7:0] pixel(input logic [63:0] addr);
        return 8'(addr ^ (addr >> 5) ^ (addr >> 11) ^ (addr >> 17) ^ (addr >> 22));
    endfunction

    function automatic logic [7:0] reconstructed(input logic [63:0] addr);
        return pixel(addr) ^ 8'he7;
    endfunction

    function automatic logic [63:0] capture_address(input int plane);
        if (plane == 0) return address(SOURCE, 0, LEFT+16, BOTTOM+63);
        return address(SOURCE, plane, LEFT/2+24, BOTTOM/2+31);
    endfunction

    function automatic logic [31:0] capture_word(input int plane);
        return 32'h8d66712a ^ (32'(plane) * 32'h14190e25);
    endfunction

    function automatic logic [7:0] source_pixel(input logic [63:0] addr, input int plane);
        logic [63:0] patched;
        logic [31:0] data;
        patched = capture_address(plane);
        data = capture_word(plane);
        if (addr >= patched && addr < patched+4) return data[8*int'(addr-patched)+:8];
        return pixel(addr);
    endfunction

    int reads_issued = 0, reads_retired = 0, peak_reads = 0, packed_rows = 0;
    always @(posedge clk) if (!reset) begin
        if (arvalid && arready) reads_issued <= reads_issued + 1;
        if (rvalid && rready && rlast) reads_retired <= reads_retired + 1;
        if (reads_issued - reads_retired > peak_reads) peak_reads <= reads_issued - reads_retired;
        if (soft_reset && response_valid) $fatal(1, "Stale codec response during soft reset");
    end

    task automatic seed_window(input logic [63:0] base, input int window_x, window_y);
        for (int plane = 0; plane < 3; plane++) begin
            int factor;
            factor = plane == 0 ? 1 : 2;
            for (int y = window_y/factor; y < (window_y+64)/factor; y++)
                for (int x = window_x/factor; x < (window_x+128)/factor; x += 32) begin
                    logic [63:0] addr;
                    logic [255:0] data;
                    addr = address(base, plane, x, y);
                    for (int b = 0; b < 32; b++) data[8*b+:8] = pixel(addr+64'(b));
                    ddr.memory[memory_index(addr)] = data;
                end
        end
    endtask

    task automatic send_word(input logic [63:0] addr, input logic [31:0] data);
        write_address = addr;
        write_word = data;
        write_valid = 1;
        do @(posedge clk); while (!write_ready);
        @(negedge clk);
        write_valid = 0;
    endtask

    task automatic request_row(input logic [63:0] addr);
        read_address = addr;
        read_valid = 1;
        do @(posedge clk); while (!read_ready);
        @(negedge clk);
        read_valid = 0;
    endtask

    task automatic check_row(input int plane, x, y, input bit use_reference, reconstructed_reference);
        logic [63:0] src, ref_addr;
        logic [7:0] expected_reference;
        int width;
        width = plane == 0 ? 16 : 8;
        src = address(SOURCE, plane, x, y);
        ref_addr = address(reference_base, plane, x, y);
        request_row(src);
        do @(negedge clk); while (!response_valid);
        // Verify the parked response as well as the accepted transfer.
        repeat (3) begin
            if (!response_valid || response_error) $fatal(1, "Packed row response failed %h", src);
            for (int b = 0; b < width; b++) begin
                expected_reference = 0;
                if (use_reference) expected_reference = reconstructed_reference ?
                    reconstructed(ref_addr+64'(b)) : pixel(ref_addr+64'(b));
                if (response_source_pixels[8*b+:8] !== source_pixel(src+64'(b), plane) ||
                    response_reference_pixels[8*b+:8] !== expected_reference)
                    $fatal(1, "Incorrect packed pixel plane=%0d x=%0d y=%0d lane=%0d", plane, x, y, b);
            end
            @(negedge clk);
        end
        response_ready = 1;
        @(negedge clk);
        response_ready = 0;
        packed_rows++;
    endtask

    task automatic write_window(input int window_x, window_y);
        for (int plane = 0; plane < 3; plane++) begin
            int factor;
            factor = plane == 0 ? 1 : 2;
            for (int y = window_y/factor; y < (window_y+64)/factor; y++)
                for (int x = window_x/factor; x < (window_x+128)/factor; x += 4) begin
                    logic [63:0] addr;
                    logic [31:0] data;
                    addr = address(reconstruction_base, plane, x, y);
                    for (int b = 0; b < 4; b++) data[8*b+:8] = reconstructed(addr+64'(b));
                    send_word(addr, data);
                end
        end
    endtask

    task automatic check_window(input int window_x, window_y);
        for (int plane = 0; plane < 3; plane++) begin
            int factor;
            factor = plane == 0 ? 1 : 2;
            for (int y = window_y/factor; y < (window_y+64)/factor; y++)
                for (int x = window_x/factor; x < (window_x+128)/factor; x += 32) begin
                    logic [63:0] addr;
                    logic [255:0] data;
                    addr = address(reconstruction_base, plane, x, y);
                    data = ddr.memory[memory_index(addr)];
                    for (int b = 0; b < 32; b++)
                        if (data[8*b+:8] !== reconstructed(addr+64'(b)))
                            $fatal(1, "Wrong reconstruction byte at %h", addr + 64'(b));
                end
        end
    endtask

    task automatic enter_codec;
        write_flush = 1;
        do @(negedge clk); while (!write_idle);
        read_invalidate = 1;
        @(negedge clk);
        read_invalidate = 0;
        write_flush = 0;
    endtask

    initial begin : scenario
        int read_start, write_start;
        seed_window(SOURCE, LEFT, BOTTOM);
        seed_window(SOURCE, RIGHT, BOTTOM);
        seed_window(SOURCE, EVICTOR, BOTTOM);
        seed_window(SOURCE, RESET_X, 0);
        seed_window(LAST, LEFT, BOTTOM);
        seed_window(LAST, RIGHT, BOTTOM);
        seed_window(LAST, EVICTOR, BOTTOM);
        repeat (5) @(negedge clk);
        reset = 0;
        @(negedge clk);
        for (int plane = 0; plane < 3; plane++) send_word(capture_address(plane), capture_word(plane));
        enter_codec();
        if (frame_write_beats != 3 || frame_read_beats != 0 || memory_error)
            $fatal(1, "Capture did not flush its three written beats");

        check_row(0, LEFT, BOTTOM, 1, 0);
        check_row(0, LEFT+16, BOTTOM+63, 1, 0);
        for (int p = 1; p < 3; p++)
            for (int x = 0; x < 32; x += 8) check_row(p, LEFT/2+x, BOTTOM/2+31, 1, 0);
        if (frame_read_beats != 768 || peak_reads != 4)
            $fatal(1, "One window did not fill once using all four read credits");
        write_window(LEFT, BOTTOM);

        check_row(0, RIGHT+112, BOTTOM+63, 1, 0);
        write_window(RIGHT, BOTTOM);
        if (frame_write_beats != 3) $fatal(1, "Independent bank evicted the left reconstruction");
        check_row(2, EVICTOR/2, BOTTOM/2, 1, 0);
        if (frame_write_beats != 3+384) $fatal(1, "Dirty eviction did not retire its writeback");
        check_window(LEFT, BOTTOM);
        write_window(EVICTOR, BOTTOM);

        write_flush = 1;
        do @(negedge clk); while (!write_idle);
        if (frame_write_beats != 3+3*384 || memory_error)
            $fatal(1, "End-of-frame flush failed");
        check_window(RIGHT, BOTTOM);
        check_window(EVICTOR, BOTTOM);
        write_flush = 0;
        frame_done = 1;
        @(negedge clk);
        frame_done = 0;

        // The next epoch sees the prior committed reconstruction as LAST.
        reference_base = RECON;
        reconstruction_base = LAST;
        enter_codec();
        check_row(0, LEFT+16, BOTTOM+63, 1, 1);
        check_row(2, LEFT/2+24, BOTTOM/2+31, 1, 1);
        read_start = reads_issued;
        request_row(address(SOURCE, 0, RESET_X, 0));
        do @(negedge clk); while (reads_issued == read_start);
        if (reads_issued == reads_retired) $fatal(1, "Test did not reset with live AXI work");
        write_start = frame_write_beats;
        soft_reset = 1;
        do @(negedge clk); while (!soft_reset_done);
        if (reads_issued != reads_retired || write_start != frame_write_beats || memory_error)
            $fatal(1, "Soft reset acknowledged with undrained AXI work");
        soft_reset = 0;
        reference_valid = 0;
        repeat (3) @(negedge clk);
        enter_codec();
        read_start = reads_issued;
        check_row(0, RESET_X, 0, 0, 0);
        check_row(2, RESET_X/2+56, 31, 0, 0);
        if (reads_issued - read_start != 128 || memory_error)
            $fatal(1, "New epoch reused an aborted window or fetched LAST");
        write_start = frame_write_beats;
        send_word(address(LAST, 0, RESET_X, 0),32'h61c39aef);
        if (dut.window_recon_idle) $fatal(1,"Reset did not reach a staged reconstruction write");
        soft_reset = 1;
        #1;
        if (soft_reset_done) $fatal(1,"Reset retired before the local write drain");
        do @(negedge clk); while (!soft_reset_done);
        if (!dut.window_recon_idle || frame_write_beats != write_start || memory_error)
            $fatal(1,"Aborted provisional reconstruction was published");
        soft_reset = 0;
        $display("AV1_WINDOW_RECON_RESET_FENCE_PASS");
        $display("AV1_WINDOWED_WORD_DDR_PASS packed_rows=%0d peak_reads=%0d frame_write_beats=%0d",
                 packed_rows, peak_reads, frame_write_beats);
        $finish;
    end

    initial begin
        #150000;
        $fatal(1, "Windowed adapter test timed out");
    end
endmodule
