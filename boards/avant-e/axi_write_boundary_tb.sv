// SPDX-License-Identifier: 0BSD
// Directed surface writes with a page-peeling burst and a partial final beat.
module axi_write_boundary_tb;
    timeunit 1ns;
    timeprecision 1ps;
    localparam int WORDS = 21;
    logic clk = 0;
    always #5 clk = !clk;

    logic rst = 1, offer = 0, codec_done_valid = 0, clear_trial = 0;
    logic [23:0] decoded_addr = 0;
    wire external_write_ready, session_active, done_valid, reference_valid, committed_bank, recovery_required;
    wire [7:0] status, awlen;
    wire awvalid, wvalid, wlast, bready;
    wire [32:0] awaddr;
    wire [255:0] wdata;
    wire [31:0] wstrb;
    int cycle = 0, trial = 0, address_count = 0, beat_count = 0, responses = 0, endings = 0;
    wire awready = cycle % 5 == 0;
    wire wready = cycle % 7 != 0 && cycle % 7 != 1;
    wire bvalid = responses < address_count && responses < endings && cycle % 4 == 0;
    wire [63:0] sample_base = trial == 0 ? 64'h1000 : 64'h2000;
    wire [63:0] decoded_pixels = 64'(decoded_addr) + sample_base;

    uhd_surface_axi #(.FRAME_BYTES(WORDS*8), .BASE0(33'h0fe0), .BASE1(33'h2000), .WRITE_BURSTS(1)) dut (
        .clk, .rst, .flush(1'b0), .memory_ready(1'b1), .au_start(offer), .four_beats(1'b1),
        .decoded_addr, .decoded_pixels, .external_ref_ready(1'b0), .external_write_valid(offer),
        .external_ref_valid(), .external_write_ready, .external_ref_sample(),
        .codec_done_valid, .codec_status(8'b0), .codec_done_ready(), .codec_reset(), .session_active,
        .done_valid, .done_ready(1'b1), .status, .reference_valid, .committed_bank, .recovery_required,
        .bus_idle(), .writes_accepted(), .reads_returned(), .writes_retired(), .commits(),
        .arvalid(), .arready(1'b0), .araddr(), .arlen(), .rvalid(1'b0), .rlast(1'b0),
        .rready(), .rresp(2'b0), .rid(7'b0), .rdata(256'b0),
        .awvalid, .awready, .awaddr, .awlen, .wvalid, .wready, .wdata, .wstrb, .wlast,
        .bvalid, .bready, .bresp(2'b0), .bid(7'b0)
    );

    assert property (@(posedge clk) disable iff (rst)
        wvalid && !wready |=> wvalid && $stable({wdata, wstrb, wlast})
    ) else $fatal(1, "active write beat changed under backpressure");

    always @(posedge clk) begin
        cycle <= cycle + 1;
        if (cycle > 300) $fatal(1, "surface write timed out");
        if (awvalid && awready) begin
            case ({trial[0], address_count[1:0]})
                3'b000: assert (awaddr == 33'h2000 && awlen == 3) else $fatal(1, "first burst");
                3'b001: assert (awaddr == 33'h2080 && awlen == 1) else $fatal(1, "tail burst");
                3'b100: assert (awaddr == 33'h0fe0 && awlen == 0) else $fatal(1, "page peel");
                3'b101: assert (awaddr == 33'h1000 && awlen == 3) else $fatal(1, "post-page burst");
                3'b110: assert (awaddr == 33'h1080 && awlen == 0) else $fatal(1, "one-beat tail");
                default: $fatal(1, "unexpected address");
            endcase
            address_count <= address_count + 1;
        end
        if (wvalid && wready) begin
            assert (wstrb == (beat_count == 5 ? 32'hff : 32'hffffffff)) else $fatal(1, "byte strobe");
            assert (wlast == (beat_count == 5 || beat_count == (trial == 0 ? 3 : 0) ||
                              (trial == 1 && beat_count == 4))) else $fatal(1, "burst end");
            for (int i = 0; i < (beat_count == 5 ? 1 : 4); i++) begin
                assert (wdata[64*i+:64] == sample_base + 64'(32*beat_count + 8*i))
                    else $fatal(1, "reordered or corrupted AXI data");
            end
            beat_count <= beat_count + 1;
            if (wlast) endings <= endings + 1;
        end
        if (bvalid && bready) responses <= responses + 1;
        if (clear_trial) begin
            address_count <= 0;
            beat_count <= 0;
            responses <= 0;
            endings <= 0;
        end
    end

    initial begin
        repeat (3) @(negedge clk);
        rst = 0;
        for (trial = 0; trial < 2; trial++) begin
            wait (session_active);
            for (int n = 0; n < WORDS; n++) begin
                @(negedge clk);
                offer = 1;
                decoded_addr = 24'(n*8);
                do @(posedge clk); while (!external_write_ready);
            end
            @(negedge clk);
            offer = 0;
            codec_done_valid = 1;
            wait (done_valid);
            assert (status == 0 && !recovery_required && responses == (trial == 0 ? 2 : 3) &&
                    beat_count == 6) else $fatal(1, "surface completed before writes retired");
            @(posedge clk);
            @(negedge clk);
            assert (reference_valid && committed_bank == (trial == 0)) else $fatal(1, "surface did not commit");
            codec_done_valid = 0;
            clear_trial = 1;
            @(negedge clk);
            clear_trial = 0;
        end
        $display("PASS: page boundary, partial beat, AXI stalls and commit after B responses");
        $finish;
    end
endmodule
