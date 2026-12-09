`timescale 1ns/1ps

module av1_dual_source_reset_tb;
    localparam logic [63:0] BASE = 64'h84000000;
    localparam logic [63:0] SOURCE_1 = 64'h84c00000;
    localparam logic [63:0] FIRST_RECON = 64'h84800000;
    localparam int HOLD_CYCLES = 64;
    logic clk = 0, ddr_clk = 0, reset = 1;
    always #2.5 clk = !clk;
    initial begin
        #0.25;
        forever #3.5 ddr_clk = !ddr_clk;
    end

    logic soft_reset = 0, soft_reset_done;
    logic in_valid = 0, in_last = 0, in_ready;
    logic [287:0] in_data;
    logic byte_valid, byte_ready, byte_last, keyframe, error;
    logic [7:0] byte_data;
    logic arvalid, arready, rvalid, rready, rlast;
    logic awvalid, awready, wvalid, wready, wlast, bvalid, bready;
    logic [63:0] araddr, awaddr;
    logic [255:0] rdata, wdata;
    logic [31:0] wstrb;
    logic [7:0] arlen, awlen;
    prores_av1_fixed_axi #(
        .FULL_PICTURE(1), .PARALLEL_TILES(1), .WINDOW_MEMORY(1), .PACKED_ROWS(1), .DUAL_SOURCE(1)
    ) dut (
        .clk, .reset, .soft_reset, .soft_reset_done,
        .in_valid, .in_last, .in_data, .in_ready, .byte_valid, .byte_ready, .byte_data, .byte_last, .keyframe, .error,
        .arvalid, .arready, .araddr, .arlen, .arsize(), .arburst(), .rvalid, .rready, .rdata, .rresp(2'b0), .rlast,
        .awvalid, .awready, .awaddr, .awlen, .awsize(), .awburst(), .wvalid, .wready, .wdata, .wstrb, .wlast,
        .bvalid, .bready, .bresp(2'b0)
    );

    wire [1:0] shared_arready, shared_rvalid, shared_rlast, shared_awready, shared_wready, shared_bvalid;
    wire [1:0][255:0] shared_rdata;
    logic hold_new_b = 0, b_staged = 0, b_visible = 0;
    wire memory_bready = !b_staged || (b_visible && bready);
    assign {arready,rvalid,rlast,awready,wready} =
        {shared_arready[1],shared_rvalid[1],shared_rlast[1],shared_awready[1],shared_wready[1]};
    assign rdata = shared_rdata[1];
    assign bvalid = b_staged && b_visible;
    queued_shared_ddr_model #(
        .FRAME_BASE(BASE), .PACKET_BYTES(4096), .FRAME_WRITE_BURST_BEATS(4), .FRAME_READ_CREDITS(4)
    ) ddr (
        .reset, .memory_clk(ddr_clk), .client_clk({clk,clk}),
        .arvalid({arvalid,1'b0}), .arready(shared_arready), .araddr({araddr,64'b0}), .arlen({arlen,8'b0}),
        .rvalid(shared_rvalid), .rready({rready,1'b0}), .rdata(shared_rdata), .rlast(shared_rlast),
        .awvalid({awvalid,1'b0}), .awready(shared_awready), .awaddr({awaddr,64'b0}), .awlen({awlen,8'b0}),
        .wvalid({wvalid,1'b0}), .wready(shared_wready), .wdata({wdata,256'b0}), .wstrb({wstrb,32'b0}),
        .wlast({wlast,1'b0}), .bvalid(shared_bvalid), .bready({memory_bready,1'b0}),
        .reserved_slots(), .contested_slots(), .mixed_client_slots(), .packet_read_beats(),
        .packet_write_beats(), .frame_read_beats(), .frame_write_beats()
    );

    // Delay new responses before presenting BVALID. Never withdraw a visible response.
    always_ff @(posedge clk) begin
        if (reset) begin
            b_staged <= 0;
            b_visible <= 0;
        end else if (shared_bvalid[1] && memory_bready) begin
            b_staged <= 1;
            b_visible <= !hold_new_b;
        end else if (bvalid && bready) begin
            b_staged <= 0;
            b_visible <= 0;
        end else if (b_staged && !hold_new_b) b_visible <= 1;
    end

    int cycles = 0, ar_accepted = 0, read_retired = 0, aw_accepted = 0, w_retired = 0, b_retired = 0;
    bit saw_second_capture = 0, saw_first_recon = 0, stop_input = 0, recovering = 0;
    bit saw_recovered_result = 0, saw_key_end = 0;
    int baseline_file, recovered_file, recovered_bytes = 0, key_bytes;
    assign byte_ready = cycles%7 != 3;

    always @(posedge clk) if (!reset) begin
        cycles <= cycles+1;
        if (arvalid && arready) ar_accepted <= ar_accepted+1;
        if (rvalid && rready && rlast) read_retired <= read_retired+1;
        if (awvalid && awready) begin
            aw_accepted <= aw_accepted+1;
            if (awaddr[63:22] == SOURCE_1[63:22]) saw_second_capture <= 1;
            if (awaddr[63:22] == FIRST_RECON[63:22]) saw_first_recon <= 1;
        end
        if (wvalid && wready && wlast) w_retired <= w_retired+1;
        if (bvalid && bready) b_retired <= b_retired+1;
        if (error) $fatal(1,"Endpoint fault during dual-source reset test");
        if (soft_reset && (in_ready || byte_valid))
            $fatal(1,"Endpoint admitted data while reset held");
        if (!recovering && (byte_valid || dut.result_valid))
            $fatal(1,"A canceled picture reached output before the fresh key input");
        if (recovering && dut.result_valid) begin
            if (!dut.result_good || saw_recovered_result || dut.source_base != BASE)
                $fatal(1,"Incorrect result for restarted source");
            saw_recovered_result <= 1;
        end
        if (recovering && byte_valid && byte_ready) begin
            int expected_byte;
            expected_byte = $fgetc(baseline_file);
            if (keyframe !== 1'b1 || expected_byte < 0 || byte_data !== 8'(expected_byte) ||
                byte_last !== (recovered_bytes+1 == key_bytes))
                $fatal(1,"Recovered key mismatch at byte %0d expected=%0h actual=%0h",
                       recovered_bytes,expected_byte,byte_data);
            $fwrite(recovered_file,"%c",byte_data);
            recovered_bytes <= recovered_bytes+1;
            if (byte_last) saw_key_end <= 1;
        end
    end

    task automatic send_packet(input string path, input int size);
        int input_file, offset;
        input_file = $fopen(path,"rb");
        if (!input_file || size <= 0) $fatal(1,"Missing ProRes AU %s",path);
        offset = 0;
        while (offset < size && !stop_input) begin
            in_data = '0;
            for (int lane=0; lane<32 && offset+lane<size; lane++) begin
                int value;
                value = $fgetc(input_file);
                if (value < 0) $fatal(1,"Short ProRes AU %s",path);
                in_data[8*lane+:8] = 8'(value);
                in_data[256+lane] = 1;
            end
            in_valid = 1;
            in_last = offset+32 >= size;
            do @(posedge clk); while (!stop_input && !in_ready);
            @(negedge clk);
            offset += 32;
        end
        in_valid = 0;
        in_last = 0;
        $fclose(input_file);
    endtask

    initial begin
        int sizes, first_bytes, second_bytes, held_after_b;
        sizes = $fopen("sizes.txt","r");
        baseline_file = $fopen("keyframe.obu","rb");
        recovered_file = $fopen("recovered.obu","wb");
        if (!sizes || !baseline_file || !recovered_file ||
            $fscanf(sizes,"%d %d %d",first_bytes,second_bytes,key_bytes) != 3)
            $fatal(1,"Missing dual-source reset fixture");
        $fclose(sizes);
        repeat (6) @(negedge clk);
        reset = 0;
        @(negedge clk);
        fork
            begin
                send_packet("packet-0.icpf",first_bytes);
                send_packet("packet-1.icpf",second_bytes);
            end
            begin
                while (!saw_second_capture || !saw_first_recon) @(negedge clk);
                if (!dut.prefenced_source.capture.encoding || !dut.capture_open || dut.source_base != BASE)
                    $fatal(1,"The two source owners were not concurrently active");
                hold_new_b = 1;
                while (!b_staged || b_visible) @(negedge clk);
                if (aw_accepted <= b_retired || w_retired <= b_retired)
                    $fatal(1,"A write response was not outstanding at reset injection");
                held_after_b = b_retired;
                stop_input = 1;
                soft_reset = 1;
                $display("AV1_DUAL_SOURCE_RESET_INJECT cycle=%0d writes=%0d responses=%0d",
                         cycles,aw_accepted,b_retired);
                repeat (HOLD_CYCLES) begin
                    @(negedge clk);
                    if (soft_reset_done !== 1'b0 || !b_staged || b_visible || b_retired != held_after_b)
                        $fatal(1,"Reset acknowledged or lost a deliberately withheld B response");
                end
                hold_new_b = 0;
                while (soft_reset_done !== 1'b1) @(negedge clk);
                if (aw_accepted != w_retired || aw_accepted != b_retired ||
                    ar_accepted != read_retired || b_staged || b_retired <= held_after_b)
                    $fatal(1,"Reset acknowledged before every physical frame transaction drained");
                $display("AV1_DUAL_SOURCE_RESET_DRAIN cycle=%0d ar=%0d aw=%0d b=%0d held_cycles=%0d",
                         cycles,ar_accepted,aw_accepted,b_retired,HOLD_CYCLES);
            end
        join
        soft_reset = 0;
        stop_input = 0;
        @(negedge clk);
        if (dut.reference_valid || dut.result_valid) $fatal(1,"Old picture survived soft reset");
        recovering = 1;
        send_packet("packet-0.icpf",first_bytes);
        while (!saw_recovered_result || !saw_key_end) @(negedge clk);
        repeat (16) @(negedge clk);
        if (recovered_bytes != key_bytes || $fgetc(baseline_file) >= 0)
            $fatal(1,"Recovered AV1 key length mismatch");
        $fclose(baseline_file);
        $fclose(recovered_file);
        $display("AV1_DUAL_SOURCE_RESET_PASS held_cycles=%0d fresh_key_bytes=%0d",HOLD_CYCLES,recovered_bytes);
        $finish;
    end

    initial begin
        #400000000;
        $fatal(1,"Dual-source reset watchdog cycle=%0d capture=%0d recon=%0d holding=%0d recovery=%0d bytes=%0d",
               cycles,saw_second_capture,saw_first_recon,hold_new_b,recovering,recovered_bytes);
    end
endmodule
