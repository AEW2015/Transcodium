`timescale 1ns/1ps
module hawkeye_dma_slot_reservation_tb;
    import hawkeye_frame_pkg::*;
    import hawkeye_mem_pkg::*;

    localparam logic [15:0] REQUESTER = 16'h0200;
    localparam frame_tag_t LEASE = {32'h01000007, 32'h02000009, 32'h0300002d};
    localparam logic [63:0] HOST_INPUT = 64'h100002000, HOST_OUTPUT = 64'h100003000;
    localparam logic [31:0] MARKER = 32'he3f94081;
    logic clk = 0, reset_n = 0;
    always #2 clk = !clk;

    logic isolated = 0, acquire_enable = 1;
    logic [1:0] active_banks = 2'b01, lease_valid = 0;
    logic [3:0] input_slot_free = 4'b0011;
    logic [1:0][31:0] lease_length = '0;
    logic [1:0][95:0] lease_tag = '0;
    logic h2c_reserve = 0, h2c_bank = 0, h2c_slot = 1;
    logic [31:0] h2c_length = 27;
    logic h2c_granted, h2c_finish = 0, h2c_finish_ok, h2c_finished, upload_publish;
    logic [1:0] upload_publish_target;
    logic [31:0] upload_publish_bytes;
    logic [3:0] input_tainted;
    logic c2h_reserve = 0, c2h_bank = 0;
    frame_tag_t c2h_tag = LEASE;
    logic c2h_granted, c2h_slot, c2h_finish = 0, c2h_finish_ok, c2h_finished;
    logic [31:0] c2h_length;
    logic host_release = 0, host_release_bank = 0, host_release_accepted;
    frame_tag_t host_release_tag = LEASE;
    logic [3:0] dma_slot_block;
    logic dma_idle;

    logic h_cmd = 0, h_ready, h_read, h_issue = 0, h_done, h_quarantine;
    logic [2:0] h_status;
    logic [255:0] h_read_tlp, rx_tlp = 0;
    logic rx_valid = 0, rx_sop = 0, rx_eop = 0;
    logic c_cmd = 0, c_ready, c_tx, c_sop, c_eop, c_done, c_quarantine;
    logic [31:0] c_host_span = 64;
    logic [2:0] c_status;
    logic [1:0] c_empty;
    logic [255:0] c_tlp;
    wire mem_request_t h_req, c_req;
    wire [255:0] h_wdata = h_req.wdata;
    mem_response_t h_rsp, c_rsp;
    logic h_owned = 0, c_owned = 0;
    logic write_error = 0, write_fence = 0, output_read = 0;
    int writes = 0, reads = 0, posts = 0, publications = 0;

    hawkeye_dma_slot_reservation reservation (.*);
    hawkeye_dma_h2c #(.DUAL_SLOT(1'b1), .COMPLETION_TIMEOUT(60), .STORE_TIMEOUT(60)) upload (
        .clk, .reset_n, .link_up(1'b1), .bus_master(1'b1), .config_valid(1'b1), .requester_id(REQUESTER),
        .cmd_valid(h_cmd), .slot_granted(h_owned), .cmd_ready(h_ready), .slot_held(),
        .cmd_bank(h2c_bank), .cmd_slot(h2c_slot), .cmd_host_base(HOST_INPUT), .cmd_host_span(32'd32),
        .cmd_length(h2c_length), .read_valid(h_read), .read_issue(h_issue), .read_tlp(h_read_tlp),
        .rx_valid, .rx_sop, .rx_eop, .rx_error(1'b0), .rx_tlp, .mem_bank(),
        .mem_request(h_req), .mem_response(h_rsp), .done_valid(h_done), .quarantine(h_quarantine),
        .done_ready(h2c_finished), .status(h_status)
    );
    hawkeye_dma_c2h #(.DUAL_SLOT(1'b1)) download (
        .clk, .reset_n, .link_up(1'b1), .bus_master(1'b1), .config_valid(1'b1), .requester_id(REQUESTER),
        .cmd_valid(c_cmd), .lease_granted(c_owned), .lease_bank(c2h_bank),
        .lease_slot(c2h_slot), .lease_length(c2h_length), .cmd_ready(c_ready), .lease_held(), .mem_bank(),
        .cmd_host_base(HOST_OUTPUT), .cmd_host_span(c_host_span), .cmd_marker(MARKER),
        .mem_request(c_req), .mem_response(c_rsp), .tx_valid(c_tx), .tx_sop(c_sop), .tx_eop(c_eop),
        .tx_empty(c_empty), .tx_tlp(c_tlp), .tx_issue(c_tx), .done_valid(c_done), .quarantine(c_quarantine),
        .done_ready(c2h_finished), .status(c_status)
    );
    assign h2c_finish_ok = h_status == 0;
    assign c2h_finish_ok = c_status == 0;
    always_comb begin
        h_rsp = '0;
        h_rsp.awready = 1;
        h_rsp.wready = 1;
        h_rsp.bvalid = write_fence;
        h_rsp.bid = 7'h7e;
        h_rsp.bresp = write_error ? 2 : 0;
        c_rsp = '0;
        c_rsp.arready = 1;
        c_rsp.rvalid = output_read;
        c_rsp.rid = 7'h7d;
        c_rsp.rlast = 1;
        c_rsp.rdata = 256'hff091827364554637281;
    end

    always @(posedge clk) begin
        if (reset_n) begin
            if (h2c_granted || h2c_finished) h_owned <= h2c_granted;
            if (c2h_granted || c2h_finished) c_owned <= c2h_granted;
            if (h_req.awvalid || h_req.wvalid) begin
                if (!h_req.awvalid || !h_req.wvalid || h_req.awid != 7'h7e || h_req.wstrb != 32'h07ff_ffff ||
                    h_req.awaddr != (h2c_slot ? 64'h0040_0000 : 64'd0) ||
                    !dma_slot_block[{h2c_bank, h2c_slot}])
                    $fatal(1, "H2C wrote outside the reserved aperture or tail mask");
                for (int byte_index = 0; byte_index < 27; byte_index++)
                    if (h_wdata[8*byte_index +: 8] != 8'(byte_index))
                        $fatal(1, "H2C changed byte %0d", byte_index);
                writes <= writes + 1;
                write_fence <= 1;
            end else if (h_req.bready) write_fence <= 0;
            if (upload_publish) publications <= publications + 1;
            if (c_req.arvalid) begin
                if (c_req.araddr != 64'h00f4_0000 || c_req.arid != 7'h7d || !dma_slot_block[1])
                    $fatal(1, "C2H selected the wrong output parity");
                reads <= reads + 1;
                output_read <= 1;
            end else if (c_req.rready) output_read <= 0;
            if (c_tx) begin
                if (!c_sop || !c_eop || c_tlp[63:48] != REQUESTER)
                    $fatal(1, "Malformed C2H packet");
                case (posts)
                    0: if (c_tlp[31:0] != 32'h60000003 || c_tlp[39:32] != 8'h1f || c_empty != 0 ||
                           {c_tlp[95:64], c_tlp[127:96]} != HOST_OUTPUT ||
                           c_tlp[255:128] != 128'h091827364554637281)
                        $fatal(1, "C2H changed the nine leased bytes");
                    1: if (c_tlp[31:0] != 32'h60000001 || c_empty != 1 ||
                           {c_tlp[95:64], c_tlp[127:96]} != HOST_OUTPUT + 32 ||
                           c_tlp[159:128] != MARKER)
                        $fatal(1, "Missing ordered C2H marker");
                    default: $fatal(1, "Unexpected extra C2H packet");
                endcase
                posts <= posts + 1;
            end
        end
    end

    task automatic probe_upload(input bit bank, slot, input logic [31:0] length, input bit expected);
        @(negedge clk);
        h2c_bank = bank;
        h2c_slot = slot;
        h2c_length = length;
        h2c_reserve = 1;
        #1;
        if (h2c_granted != expected) $fatal(1, "Wrong H2C aperture/grant decision");
        h2c_reserve = 0;
    endtask

    task automatic run_upload(input bit slot, input logic [7:0] completion_tag);
        @(negedge clk);
        h2c_slot = slot;
        h2c_bank = 0;
        h2c_length = 27;
        h2c_reserve = 1;
        #1;
        if (!h2c_granted) $fatal(1, "Available H2C slot was denied");
        @(negedge clk);
        h2c_reserve = 0;
        h_cmd = 1;
        #1;
        if (!h_ready || !dma_slot_block[{1'b0, slot}]) $fatal(1, "H2C started without its own reservation");
        @(negedge clk);
        h_cmd = 0;
        if (!h_read || h_read_tlp[31:0] != 32'h20000008 ||
            {h_read_tlp[95:64], h_read_tlp[127:96]} != HOST_INPUT)
            $fatal(1, "Incorrect H2C memory request");
        h_issue = 1;
        @(negedge clk);
        h_issue = 0;
        rx_valid = 1;
        rx_sop = 1;
        rx_tlp = 0;
        rx_tlp[31:0] = 32'h4a000008;
        rx_tlp[63:32] = 32;
        rx_tlp[95:64] = {REQUESTER, completion_tag, 8'd0};
        for (int i = 0; i < 16; i++) rx_tlp[128+8*i +: 8] = 8'(i);
        @(negedge clk);
        rx_sop = 0;
        rx_eop = 1;
        rx_tlp = 0;
        for (int i = 0; i < 16; i++) rx_tlp[8*i +: 8] = 8'(16+i);
        @(negedge clk);
        rx_valid = 0;
        rx_eop = 0;
        wait (h_done);
        @(negedge clk);
        if (upload_publish || !dma_slot_block[{1'b0, slot}]) $fatal(1, "Upload published before finish");
    endtask

    task automatic return_upload(input bit published);
        h2c_finish = 1;
        #1;
        if (!h2c_finished || upload_publish != published ||
            (published && (upload_publish_target != {h2c_bank, h2c_slot} || upload_publish_bytes != 27)))
            $fatal(1, "Unexpected H2C publication or failed return");
        @(negedge clk);
        h2c_finish = 0;
    endtask

    task automatic probe_download(input frame_tag_t tag, input bit expected);
        @(negedge clk);
        c2h_tag = tag;
        c2h_reserve = 1;
        #1;
        if (c2h_granted != expected) $fatal(1, "Incorrect C2H tag or range decision");
        c2h_reserve = 0;
    endtask

    task automatic acquire_download(input int span);
        @(negedge clk);
        c2h_tag = LEASE;
        c_host_span = span;
        c2h_reserve = 1;
        #1;
        if (!c2h_granted || !c2h_slot || c2h_length != 9) $fatal(1, "Exact C2H lease was unavailable");
        @(negedge clk);
        c2h_reserve = 0;
    endtask

    task automatic launch_download;
        c_cmd = 1;
        #1;
        if (!c_ready || !dma_slot_block[1]) $fatal(1, "C2H started without its own reservation");
        @(negedge clk);
        c_cmd = 0;
        wait (c_done);
        @(negedge clk);
    endtask

    task automatic return_download;
        c2h_finish = 1;
        #1;
        if (!c2h_finished) $fatal(1, "Exact C2H finish was rejected");
        @(negedge clk);
        c2h_finish = 0;
    endtask

    task automatic release_probe(input frame_tag_t tag, input bit expected);
        @(negedge clk);
        host_release_tag = tag;
        host_release = 1;
        #1;
        if (host_release_accepted != expected) $fatal(1, "Unexpected host release decision");
        @(negedge clk);
        host_release = 0;
    endtask

    initial begin
        repeat (4) @(negedge clk);
        reset_n = 1;
        probe_upload(0, 1, 32'h003f_ff80, 1);
        probe_upload(0, 1, 32'h003f_ff81, 0);
        probe_upload(0, 1, 0, 0);
        probe_upload(1, 1, 27, 0);
        run_upload(1, 8'h1e);
        if (h_quarantine || h_status != 0 || writes != 1) $fatal(1, "Exact slot 1 upload did not fence");
        h2c_length = 28;
        h2c_finish = 1;
        #1;
        if (h2c_finished || upload_publish) $fatal(1, "Mismatched upload extent released ownership");
        h2c_finish = 0;
        h2c_length = 27;
        return_upload(1);
        if (input_tainted || publications != 1) $fatal(1, "Fenced input was not published exactly once");

        write_error = 1;
        run_upload(1, 8'h1e);
        if (h_quarantine || h_status != 5) $fatal(1, "Write fence error was not observed");
        return_upload(0);
        if (!input_tainted[1] || !dma_idle || publications != 1)
            $fatal(1, "Aborted upload lost its poison or published data");
        write_error = 0;
        run_upload(1, 8'h1e);
        isolated = 1;
        return_upload(0);
        if (!input_tainted[1] || !dma_idle || publications != 1)
            $fatal(1, "Isolation published an otherwise fenced upload");
        isolated = 0;

        lease_valid[0] = 1;
        lease_length[0] = 32'h0001_0001;
        lease_tag[0] = LEASE;
        probe_download(LEASE, 0);
        lease_length[0] = 32'h0001_0000;
        probe_download(LEASE, 1);
        lease_length[0] = 9;
        probe_upload(0, 1, 27, 0);
        probe_download(LEASE ^ (96'd1 << 64), 0);
        probe_download(LEASE ^ (96'd1 << 32), 0);
        probe_download(LEASE ^ 96'd2, 0);
        acquire_download(32);
        launch_download();
        if (c_status != 1 || c_quarantine || reads || posts) $fatal(1, "Invalid C2H span published data");
        return_download();
        release_probe(LEASE, 0);

        acquire_download(64);
        probe_upload(0, 1, 27, 0);
        run_upload(0, 8'h1e);
        if (dma_slot_block != 4'b0011) $fatal(1, "Independent parity reservations did not coexist");
        return_upload(1);
        launch_download();
        if (c_status != 0 || c_quarantine || reads != 1 || posts != 2)
            $fatal(1, "C2H exact payload and marker did not retire");
        release_probe(LEASE, 0);
        c2h_tag = LEASE ^ 96'd2;
        c2h_finish = 1;
        #1;
        if (c2h_finished || !dma_slot_block[1]) $fatal(1, "Wrong full-tag finish freed the active lease");
        c2h_finish = 0;
        c2h_tag = LEASE;
        return_download();
        release_probe(LEASE ^ (96'd1 << 64), 0);
        release_probe(LEASE ^ (96'd1 << 32), 0);
        release_probe(LEASE ^ 96'd2, 0);
        @(negedge clk);
        host_release_tag = LEASE;
        host_release = 1;
        c2h_reserve = 1;
        #1;
        if (!host_release_accepted || c2h_granted) $fatal(1, "A releasing lease was granted again");
        @(negedge clk);
        host_release = 0;
        c2h_reserve = 0;
        release_probe(LEASE, 0);
        lease_valid = 0;

        run_upload(1, 8'h1f);
        if (!h_quarantine || h_status != 3 || !input_tainted[1] || dma_slot_block != 4'b0010 ||
            publications != 2 || writes != 4)
            $fatal(1, "Uncertain H2C reused its quarantined slot or published bytes");
        $display("HAWKEYE_DMA_SLOT_RESERVATION_PASS exact slot 1 H2C and C2H, full-tag release, bounds, alias denial, abort and quarantine");
        $finish;
    end

    initial begin
        #8000;
        $fatal(1, "Slot reservation model watchdog");
    end
endmodule
