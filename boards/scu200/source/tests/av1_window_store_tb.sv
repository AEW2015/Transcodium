`timescale 1ns/1ps

module av1_window_store_tb #(parameter int READ_CREDITS = 4);
    localparam int WINDOW_BEATS = 384;
    localparam int Y_PITCH = 2048, C_PITCH = 1024;
    typedef logic [2:0][63:0] bases_t;
    logic clk = 0, reset = 1;
    always #2.5 clk = !clk;

    logic fill_valid = 0, fill_ready, fill_bank, fill_use_reference;
    bases_t fill_source, fill_reference;
    logic fill_done_valid, fill_done_ready = 0, fill_done_bank, fill_error;
    logic read_valid = 0, read_ready, read_bank;
    logic [8:0] read_beat;
    logic read_response_valid, read_response_ready = 0;
    logic [255:0] read_source_data, read_reference_data;
    logic recon_valid = 0, recon_ready, recon_bank, recon_idle;
    int pending_flush_stalls = 0;
    logic [8:0] recon_beat;
    logic [255:0] recon_data;
    logic [31:0] recon_strb;
    logic flush_valid = 0, flush_ready, flush_bank;
    bases_t flush_destination;
    logic flush_done_valid, flush_done_ready = 0, flush_done_bank, flush_error;

    logic m_axi_arvalid, m_axi_arready, m_axi_rvalid = 0, m_axi_rready, m_axi_rlast;
    logic [63:0] m_axi_araddr;
    logic [7:0] m_axi_arlen;
    logic [2:0] m_axi_arsize;
    logic [1:0] m_axi_arburst, m_axi_rresp;
    logic [255:0] m_axi_rdata;
    logic m_axi_awvalid, m_axi_awready, m_axi_wvalid, m_axi_wready;
    logic m_axi_wlast, m_axi_bvalid, m_axi_bready;
    logic [63:0] m_axi_awaddr;
    logic [7:0] m_axi_awlen;
    logic [2:0] m_axi_awsize;
    logic [1:0] m_axi_awburst, m_axi_bresp;
    logic [255:0] m_axi_wdata;
    logic [31:0] m_axi_wstrb;

    av1_window_store #(.READ_CREDITS(READ_CREDITS)) dut (.*);
    always @(posedge clk)
        if (!reset && flush_valid && !recon_idle && dut.pending_bank == flush_bank) begin
            if (flush_ready) $fatal(1,"Flush overtook its staged reconstruction write");
            pending_flush_stalls++;
        end

    function automatic bases_t window_base(input logic [63:0] base, input int x, y);
        bases_t planes;
        planes[0] = base + 64'(x + y * Y_PITCH);
        planes[1] = base + 64'(Y_PITCH * 1088 + x/2 + y/2 * C_PITCH);
        planes[2] = base + 64'(Y_PITCH * 1088 + C_PITCH * 544 + x/2 + y/2 * C_PITCH);
        return planes;
    endfunction

    function automatic logic [63:0] expected_row_address(input bases_t planes, input int row);
        if (row < 64) return planes[0] + 64'(row * Y_PITCH);
        if (row < 96) return planes[1] + 64'((row - 64) * C_PITCH);
        return planes[2] + 64'((row - 96) * C_PITCH);
    endfunction

    function automatic logic [63:0] expected_beat_address(input bases_t planes, input int beat);
        if (beat < 256) return planes[0] + 64'(beat/4 * Y_PITCH + beat%4 * 32);
        if (beat < 320) return planes[1] + 64'((beat-256)/2 * C_PITCH + beat%2 * 32);
        return planes[2] + 64'((beat-320)/2 * C_PITCH + beat%2 * 32);
    endfunction

    function automatic logic [255:0] pixels(input logic [63:0] address);
        logic [255:0] data;
        for (int i = 0; i < 32; i++)
            data[8*i+:8] = 8'((address >> 5) ^ (address >> 12) ^ (address >> 19) ^
                              (address >> 23) ^ 64'(i * 13));
        return data;
    endfunction

    int cycle = 0, total_ars = 0, total_reads = 0, total_aws = 0, total_writes = 0;
    int ar_in_transaction = 0, aw_in_transaction = 0;
    bases_t expected_source, expected_reference, expected_destination;
    bit expected_inter, inject_r_error = 0, inject_b_error = 0;
    int peak_reads = 0, overlapping_cycles = 0;

    // Ordered single-ID AXI memory with deterministic address, data and
    // response stalls. Read responses are separated by a model turnaround.
    typedef struct packed {
        logic [63:0] address;
        logic [7:0] length;
        int available;
        bit bad;
    } read_request_t;
    read_request_t read_queue [16];
    int read_head = 0, read_tail = 0, data_index = 0;
    logic write_live = 0;
    logic [63:0] write_addr;
    int write_index = 0, write_length;
    int b_due [16];
    bit b_bad [16];
    int b_head = 0, b_tail = 0;
    bit ar_held = 0, aw_held = 0, w_held = 0;
    logic [71:0] previous_ar, previous_aw;
    logic [288:0] previous_w;

    assign m_axi_arready = !reset && cycle%5 != 0 && read_tail-read_head < 16;
    assign m_axi_awready = !reset && !write_live && cycle%7 != 2;
    assign m_axi_wready = !reset && write_live && cycle%5 != 1;
    assign m_axi_bvalid = !reset && b_head < b_tail && cycle >= b_due[b_head%16];
    assign m_axi_bresp = b_bad[b_head%16] ? 2'b10 : 2'b00;

    always @(posedge clk) if (!reset) begin
        cycle <= cycle + 1;
        if (ar_held && (!m_axi_arvalid || {m_axi_araddr,m_axi_arlen} !== previous_ar))
            $fatal(1,"Read request changed under backpressure");
        if (aw_held && (!m_axi_awvalid || {m_axi_awaddr,m_axi_awlen} !== previous_aw))
            $fatal(1,"Write request changed under backpressure");
        if (w_held && (!m_axi_wvalid || {m_axi_wdata,m_axi_wstrb,m_axi_wlast} !== previous_w))
            $fatal(1,"Write data changed under backpressure");
        ar_held <= m_axi_arvalid && !m_axi_arready;
        aw_held <= m_axi_awvalid && !m_axi_awready;
        w_held <= m_axi_wvalid && !m_axi_wready;
        previous_ar <= {m_axi_araddr,m_axi_arlen};
        previous_aw <= {m_axi_awaddr,m_axi_awlen};
        previous_w <= {m_axi_wdata,m_axi_wstrb,m_axi_wlast};
        if (m_axi_arvalid && m_axi_arready) begin
            int row;
            row = ar_in_transaction%128;
            if (m_axi_araddr !== expected_row_address(
                ar_in_transaction < 128 ? expected_source : expected_reference, row) ||
                m_axi_arlen != (row < 64 ? 3 : 1) || m_axi_arsize != 5 || m_axi_arburst != 1 ||
                m_axi_araddr[11:0] + (int'(m_axi_arlen)+1)*32 > 4096 ||
                (ar_in_transaction >= 128 && !expected_inter))
                $fatal(1,"Invalid read request at row %0d addr=%h length=%0d",
                       ar_in_transaction, m_axi_araddr, m_axi_arlen);
            read_queue[read_tail%16] <= {m_axi_araddr,m_axi_arlen,cycle+11,
                                       inject_r_error && ar_in_transaction == 7};
            read_tail <= read_tail + 1;
            ar_in_transaction <= ar_in_transaction + 1;
            total_ars <= total_ars + 1;
        end
        if (read_tail-read_head > peak_reads) peak_reads <= read_tail-read_head;
        if (m_axi_rvalid && m_axi_rready) begin
            total_reads <= total_reads + 1;
            m_axi_rvalid <= 0;
            if (m_axi_rlast) begin
                read_head <= read_head + 1;
                data_index <= 0;
            end else if (cycle%7 != 3) begin
                m_axi_rvalid <= 1;
                m_axi_rdata <= pixels(read_queue[read_head%16].address + 64'((data_index+1)*32));
                m_axi_rlast <= data_index+1 == int'(read_queue[read_head%16].length);
                data_index <= data_index + 1;
            end else data_index <= data_index + 1;
        end else if (!m_axi_rvalid && read_head != read_tail &&
                     cycle >= read_queue[read_head%16].available && cycle%7 != 3) begin
            m_axi_rvalid <= 1;
            m_axi_rdata <= pixels(read_queue[read_head%16].address + 64'(data_index*32));
            m_axi_rlast <= data_index == int'(read_queue[read_head%16].length);
            m_axi_rresp <= read_queue[read_head%16].bad ? 2'b10 : 2'b00;
        end

        if (m_axi_awvalid && m_axi_awready) begin
            if (m_axi_awaddr !== expected_row_address(expected_destination, aw_in_transaction) ||
                m_axi_awlen != (aw_in_transaction < 64 ? 3 : 1) ||
                m_axi_awsize != 5 || m_axi_awburst != 1 ||
                m_axi_awaddr[11:0] + (int'(m_axi_awlen)+1)*32 > 4096)
                $fatal(1,"Invalid write request at row %0d",aw_in_transaction);
            write_live <= 1;
            write_addr <= m_axi_awaddr;
            write_length <= int'(m_axi_awlen);
            write_index <= 0;
            aw_in_transaction <= aw_in_transaction + 1;
            total_aws <= total_aws + 1;
        end
        if (m_axi_wvalid && m_axi_wready) begin
            if (m_axi_wdata !== pixels(write_addr + 64'(write_index*32)) ||
                m_axi_wstrb !== '1 || m_axi_wlast != (write_index == write_length))
                $fatal(1,"Write mismatch at row %0d beat %0d addr=%h",
                       aw_in_transaction-1,write_index,write_addr);
            total_writes <= total_writes + 1;
            if (m_axi_wlast) begin
                write_live <= 0;
                b_due[b_tail%16] <= cycle+14;
                b_bad[b_tail%16] <= inject_b_error && aw_in_transaction == 128;
                b_tail <= b_tail + 1;
            end else write_index <= write_index + 1;
        end
        if (m_axi_bvalid && m_axi_bready) b_head <= b_head + 1;
        if (m_axi_rvalid && m_axi_rready && m_axi_wvalid && m_axi_wready)
            overlapping_cycles <= overlapping_cycles + 1;
    end

    task automatic fetch_window(input bit bank, inter, input bases_t src, ref_base,
                                input bit fault, input bit misaligned);
        automatic int ar_start = total_ars;
        automatic int r_start = total_reads;
        automatic int start_cycle = cycle;
        expected_source = src;
        expected_reference = ref_base;
        expected_inter = inter;
        ar_in_transaction = 0;
        inject_r_error = fault;
        fill_bank = bank;
        fill_use_reference = inter;
        fill_source = src;
        fill_reference = ref_base;
        fill_valid = 1;
        do @(posedge clk); while (!fill_ready);
        @(negedge clk);
        fill_valid = 0;
        while (!fill_done_valid) @(negedge clk);
        if (fill_error !== (fault || misaligned) || fill_done_bank != bank)
            $fatal(1,"Unexpected fill completion for bank %0d",bank);
        if (total_ars-ar_start != (misaligned ? 0 : (inter ? 256 : 128)) ||
            total_reads-r_start != (misaligned ? 0 : (inter ? 768 : 384)))
            $fatal(1,"Unexpected fill traffic");
        $display("AV1_WINDOW_FILL bank=%0d inter=%0d fault=%0d requests=%0d beats=%0d cycles=%0d",
                 bank,inter,fill_error,total_ars-ar_start,total_reads-r_start,cycle-start_cycle);
        repeat (3) begin
            @(negedge clk);
            if (!fill_done_valid || fill_ready) $fatal(1,"Fill completion lost under stall");
        end
        fill_done_ready = 1;
        @(negedge clk);
        fill_done_ready = 0;
    endtask

    task automatic write_window(input bit bank, partial, input bases_t dst);
        for (int i = 0; i < WINDOW_BEATS; i++) begin
            logic [255:0] expected;
            expected = pixels(expected_beat_address(dst,i));
            recon_valid = 1;
            recon_bank = bank;
            recon_beat = 9'(i);
            recon_data = partial ? {~expected[255:128],expected[127:0]} : expected;
            recon_strb = partial ? 32'h0000ffff : '1;
            do @(posedge clk); while (!recon_ready);
            @(negedge clk);
            if (partial) begin
                recon_data = {expected[255:128],~expected[127:0]};
                recon_strb = 32'hffff0000;
                do @(posedge clk); while (!recon_ready);
                @(negedge clk);
            end
        end
        recon_valid = 0;
    endtask

    task automatic check_window(input bit bank, inter, input bases_t src, ref_base);
        // Permute reads to cover arbitrary access order as well as each bank.
        for (int n = 0; n < WINDOW_BEATS; n++) begin
            int i;
            i = (n*5)%WINDOW_BEATS;
            read_bank = bank;
            read_beat = 9'(i);
            read_valid = 1;
            do @(posedge clk); while (!read_ready);
            @(negedge clk);
            read_valid = 0;
            repeat (1+(n%3)) begin
                if (!read_response_valid || read_source_data !== pixels(expected_beat_address(src,i)) ||
                    read_reference_data !== (inter ? pixels(expected_beat_address(ref_base,i)) : '0))
                    $fatal(1,"Local read mismatch bank=%0d beat=%0d",bank,i);
                @(negedge clk);
            end
            read_response_ready = 1;
            @(negedge clk);
            read_response_ready = 0;
        end
    endtask

    task automatic flush_window(input bit bank, input bases_t dst, input bit fault, misaligned);
        automatic int aw_start = total_aws;
        automatic int w_start = total_writes;
        automatic int start_cycle = cycle;
        expected_destination = dst;
        aw_in_transaction = 0;
        inject_b_error = fault;
        flush_bank = bank;
        flush_destination = dst;
        flush_valid = 1;
        do @(posedge clk); while (!flush_ready);
        @(negedge clk);
        flush_valid = 0;
        while (!flush_done_valid) @(negedge clk);
        if (flush_error !== (fault || misaligned) || flush_done_bank != bank || b_head != b_tail)
            $fatal(1,"Unexpected flush completion for bank %0d",bank);
        if (total_aws-aw_start != (misaligned ? 0 : 128) || total_writes-w_start != (misaligned ? 0 : 384))
            $fatal(1,"Unexpected reconstruction flush traffic");
        $display("AV1_WINDOW_FLUSH bank=%0d fault=%0d requests=%0d beats=%0d cycles=%0d",
                 bank,flush_error,total_aws-aw_start,total_writes-w_start,cycle-start_cycle);
        repeat (3) begin
            @(negedge clk);
            if (!flush_done_valid || flush_ready) $fatal(1,"Flush completion lost under stall");
        end
        flush_done_ready = 1;
        @(negedge clk);
        flush_done_ready = 0;
    endtask

    initial begin
        bases_t source0, source1, reference0, reference1, destination0, destination1, misaligned;
        source0 = window_base(64'h84000000, 1664, 1024);
        reference0 = window_base(64'h84400000, 1664, 1024);
        destination0 = window_base(64'h84800000, 1664, 1024);
        source1 = window_base(64'h84000000, 1792, 1024);
        reference1 = window_base(64'h84400000, 1792, 1024);
        destination1 = window_base(64'h84800000, 1792, 1024);
        misaligned = source0;
        misaligned[0] = misaligned[0] + 32;
        repeat (4) @(negedge clk);
        reset = 0;
        fetch_window(0,1,source0,reference0,0,0);
        write_window(0,1,destination0);
        fork
            fetch_window(1,1,source1,reference1,0,0);
            flush_window(0,destination0,0,0);
            check_window(0,1,source0,reference0);
            write_window(1,0,destination1);
        join
        fork
            check_window(1,1,source1,reference1);
            flush_window(1,destination1,1,0);
        join
        fetch_window(1,0,source1,reference1,0,0);
        check_window(1,0,source1,reference1);
        fetch_window(0,1,source0,reference0,1,0);
        read_bank = 0;
        read_beat = 0;
        @(negedge clk);
        if (read_ready) $fatal(1,"Failed fill left the bank readable");
        fetch_window(0,1,misaligned,reference0,0,1);
        flush_window(0,misaligned,0,1);
        if (peak_reads != READ_CREDITS || overlapping_cycles == 0)
            $fatal(1,"No credit or overlap coverage");
        if (pending_flush_stalls != 1)
            $fatal(1,"Expected one staged write before opening its flush: %0d",pending_flush_stalls);
        $display("AV1_WINDOW_RECON_FENCE_PASS pending_flush_stalls=%0d",pending_flush_stalls);
        $display("AV1_WINDOW_STORE_PASS peak_reads=%0d overlapping_cycles=%0d",
                 peak_reads,overlapping_cycles);
        $finish;
    end

    initial begin
        #250000;
        $fatal(1,"Window store watchdog");
    end
endmodule
