`timescale 1ns/1ps
// Exercise the unchanged production surface bridge with the stripe AXI master.
module av1_camera_stripe_cdc_tb;
    localparam logic [32:0] Y = 33'h1_0050_0020, UV = 33'h0300_0060;
    localparam int DEPTH = 16;
    logic codec_clk = 0, memory_clk = 0, codec_rst = 1, memory_rst = 1;
    always #4ns codec_clk <= ~codec_clk;
    always #2.5ns memory_clk <= ~memory_clk;

    logic cmd_valid = 0, cmd_ready, cmd_bank = 0, fault_case = 0;
    logic [4:0] cmd_stripe = 0;
    logic [31:0] cmd_lease = 0;
    logic done_valid, done_ready = 0, done_slot, done_bank;
    logic [31:0] done_lease;
    logic [4:0] done_stripe;
    logic [1:0] done_status;
    logic line_valid, line_ready, line_bank, line_uv;
    logic [5:0] line_row, line_column;
    logic [255:0] line_data;
    logic c_arvalid, c_arready, c_rvalid, c_rready, c_rlast;
    logic m_arvalid, m_arready, m_rvalid, m_rready;
    logic [32:0] c_araddr, m_araddr;
    logic [7:0] c_arlen, m_arlen;
    logic [6:0] c_arid, c_rid;
    logic [1:0] c_rresp, m_rresp;
    logic [255:0] c_rdata, m_rdata;

    int codec_cycles = 0, memory_cycles = 0;
    int issued = 0, returned = 0, checked = 0;
    int peak = 0, codec_pending = 0, codec_peak = 0;
    int ar_stalls = 0, r_stalls = 0, line_stalls = 0;
    int start_issued, start_returned, start_checked;
    logic [32:0] addresses[DEPTH];
    int due[DEPTH], queue_head = 0, queue_tail = 0;
    logic errors[DEPTH];

    av1_camera_stripe_reader reader (
        .clk(codec_clk), .rst(codec_rst), .cmd_valid, .cmd_ready, .cmd_slot(1'b1),
        .cmd_bank, .cmd_lease, .cmd_stripe, .cmd_y(Y), .cmd_uv(UV), .line_valid, .line_ready,
        .line_bank, .line_uv, .line_row, .line_column, .line_data,
        .done_valid, .done_ready, .done_slot, .done_bank, .done_lease, .done_stripe, .done_status,
        .arvalid(c_arvalid), .arready(c_arready), .araddr(c_araddr), .arlen(c_arlen), .arid(c_arid),
        .rvalid(c_rvalid), .rready(c_rready), .rdata(c_rdata), .rid(c_rid), .rresp(c_rresp), .rlast(c_rlast)
    );
    surface_axi_clock_bridge bridge (
        .codec_clk, .codec_rst, .memory_clk, .memory_rst,
        .c_arvalid, .c_arready, .c_araddr, .c_arlen, .c_rvalid, .c_rlast, .c_rready, .c_rresp, .c_rid, .c_rdata,
        .c_awvalid(1'b0), .c_awready(), .c_awaddr('0), .c_wvalid(1'b0), .c_wready(), .c_wdata('0), .c_wstrb('0),
        .c_bvalid(), .c_bready(1'b1), .c_bresp(), .c_bid(),
        .arvalid(m_arvalid), .arready(m_arready), .araddr(m_araddr), .arlen(m_arlen),
        .rvalid(m_rvalid), .rlast(1'b1), .rready(m_rready), .rresp(m_rresp), .rid(7'd2), .rdata(m_rdata),
        .awvalid(), .awready(1'b0), .awaddr(), .wvalid(), .wready(1'b0), .wdata(), .wstrb(),
        .bvalid(1'b0), .bready(), .bresp('0), .bid('0)
    );

    function automatic int luma_lines(logic [4:0] stripe);
        return stripe == 16 ? 3360 : 3840;
    endfunction
    function automatic logic [32:0] line_address(logic [4:0] stripe, int index);
        if (index < luma_lines(stripe)) return Y + 33'(3840 * int'(stripe) + index) * 32;
        return UV + 33'(1920 * int'(stripe) + index - luma_lines(stripe)) * 32;
    endfunction
    function automatic logic [255:0] payload(logic [32:0] address);
        logic [255:0] data;
        for (int word = 0; word < 8; ++word)
            data[32*word +: 32] = address[31:0] ^ 32'(address[32]) ^ (32'h9e3779b9 * (32'(word) + 1));
        return data;
    endfunction

    assign m_arready = !memory_rst && issued - returned < DEPTH && memory_cycles % 17 >= 4;
    assign m_rvalid = !memory_rst && issued > returned && due[queue_head] <= memory_cycles;
    assign m_rresp = errors[queue_head] ? 2'b10 : 2'b00;
    assign m_rdata = payload(addresses[queue_head]);
    assign line_ready = !codec_rst && codec_cycles % 83 >= 29;

    always @(posedge memory_clk) begin
        if (!memory_rst) begin
            if (issued - returned > peak) peak <= issued - returned;
            memory_cycles <= memory_cycles + 1;
            if (m_arvalid && !m_arready) ar_stalls <= ar_stalls + 1;
            if (m_rvalid && !m_rready) r_stalls <= r_stalls + 1;
            if (m_arvalid && m_arready) begin
                assert (m_araddr == line_address(cmd_stripe, issued - start_issued) && m_arlen == 0)
                    else $fatal(1, "crossed memory request order, address or length");
                addresses[queue_tail] <= m_araddr;
                due[queue_tail] <= memory_cycles + 38 + ((issued - start_issued) % 5);
                errors[queue_tail] <= fault_case && issued - start_issued == 8;
                queue_tail <= (queue_tail + 1) % DEPTH;
                issued <= issued + 1;
            end
            if (m_rvalid && m_rready) begin
                queue_head <= (queue_head + 1) % DEPTH;
                returned <= returned + 1;
            end
        end
    end
    always @(posedge codec_clk) begin
        if (!codec_rst) begin
            codec_cycles <= codec_cycles + 1;
            if (c_arvalid) assert (c_arid == 2) else $fatal(1, "wrong requester owner");
            if (codec_pending > codec_peak) codec_peak <= codec_pending;
            case ({c_arvalid && c_arready, c_rvalid && c_rready && c_rlast})
                2'b10: codec_pending <= codec_pending + 1;
                2'b01: codec_pending <= codec_pending - 1;
                default: begin end
            endcase
            if (line_valid && !line_ready) line_stalls <= line_stalls + 1;
            if (line_valid && line_ready) begin
                automatic int index = checked - start_checked;
                automatic bit chroma = index >= luma_lines(cmd_stripe);
                automatic int plane_index = chroma ? index - luma_lines(cmd_stripe) : index;
                assert (line_bank == cmd_bank && line_uv == chroma &&
                        line_row == 6'(plane_index / 60) && line_column == 6'(plane_index % 60) &&
                        line_data == payload(line_address(cmd_stripe, index)))
                    else $fatal(1, "crossed stripe line data or coordinates");
                checked <= checked + 1;
            end
        end
    end
    assert property (@(posedge memory_clk) disable iff (memory_rst)
        m_arvalid && !m_arready |=> m_arvalid && $stable({m_araddr, m_arlen}));
    assert property (@(posedge codec_clk) disable iff (codec_rst)
        c_rvalid && !c_rready |=> c_rvalid && $stable({c_rdata, c_rid, c_rresp, c_rlast}));

    task automatic check_stripe(logic [4:0] stripe, int valid_lines, bit inject_fault);
        int start_cycle;
        @(negedge codec_clk);
        start_issued = issued;
        start_returned = returned;
        start_checked = checked;
        start_cycle = codec_cycles;
        fault_case = inject_fault;
        cmd_stripe = stripe;
        cmd_lease = cmd_lease + 1;
        cmd_bank = cmd_lease[0];
        cmd_valid = 1;
        @(posedge codec_clk);
        assert (cmd_ready);
        @(negedge codec_clk);
        cmd_valid = 0;
        wait (done_valid);
        repeat (8) begin
            @(negedge codec_clk);
            assert (done_valid && done_slot && done_bank == cmd_bank && done_lease == cmd_lease &&
                    done_stripe == stripe && done_status == (inject_fault ? 2'd2 : 2'd0));
            assert (checked - start_checked == valid_lines && issued == returned && codec_pending == 0);
            assert (!line_valid && !m_arvalid && !m_rvalid && !c_rvalid);
        end
        if (inject_fault) begin
            assert (returned - start_returned > valid_lines + 1);
        end else begin
            assert (issued - start_issued == valid_lines);
        end
        $display("STRIPE_CDC %0d %0d %0d %0d %0d", stripe, inject_fault, valid_lines,
                 issued - start_issued, codec_cycles - start_cycle - 8);
        done_ready = 1;
        @(negedge codec_clk);
        done_ready = 0;
    endtask

    initial begin
        fork
            begin repeat (8) @(negedge codec_clk); codec_rst = 0; end
            begin repeat (8) @(negedge memory_clk); memory_rst = 0; end
        join
        check_stripe(0, 5760, 0);
        check_stripe(1, 8, 1);
        check_stripe(16, 5040, 0);
        $display("STRIPE_CDC_TOTAL %0d %0d %0d %0d %0d", codec_peak, peak, ar_stalls, r_stalls, line_stalls);
        assert (codec_peak == DEPTH && peak > 1 && peak <= DEPTH && ar_stalls > 0 && r_stalls > 0 && line_stalls > 0);
        $finish;
    end
    initial begin
        #2ms;
        $fatal(1, "stripe CDC test timeout");
    end
endmodule
