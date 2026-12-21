module hawkeye_codec_emif #(
    parameter bit BANK_B_TRAFFIC = 1'b1
) (
    input wire clk_125m,
    input wire a_memory_ref_clock,
    output wire a_clock_feedback,
    input wire a_bank_b_emif_oct_oct_rzqin,
    output wire [0:0] a_bank_b_emif_mem_mem_ck,
    output wire [0:0] a_bank_b_emif_mem_mem_ck_n,
    output wire [16:0] a_bank_b_emif_mem_mem_a,
    output wire [0:0] a_bank_b_emif_mem_mem_act_n,
    output wire [1:0] a_bank_b_emif_mem_mem_ba,
    output wire [0:0] a_bank_b_emif_mem_mem_bg,
    output wire [0:0] a_bank_b_emif_mem_mem_cke,
    output wire [0:0] a_bank_b_emif_mem_mem_cs_n,
    output wire [0:0] a_bank_b_emif_mem_mem_odt,
    output wire [0:0] a_bank_b_emif_mem_mem_reset_n,
    inout wire [3:0] a_bank_b_emif_mem_mem_dqs,
    inout wire [3:0] a_bank_b_emif_mem_mem_dqs_n,
    inout wire [31:0] a_bank_b_emif_mem_mem_dq,
    inout wire [3:0] a_bank_b_emif_mem_mem_dbi_n,
    input wire b_memory_ref_clock,
    input wire b_bank_b_emif_oct_oct_rzqin,
    output wire [0:0] b_bank_b_emif_mem_mem_ck,
    output wire [0:0] b_bank_b_emif_mem_mem_ck_n,
    output wire [16:0] b_bank_b_emif_mem_mem_a,
    output wire [0:0] b_bank_b_emif_mem_mem_act_n,
    output wire [1:0] b_bank_b_emif_mem_mem_ba,
    output wire [0:0] b_bank_b_emif_mem_mem_bg,
    output wire [0:0] b_bank_b_emif_mem_mem_cke,
    output wire [0:0] b_bank_b_emif_mem_mem_cs_n,
    output wire [0:0] b_bank_b_emif_mem_mem_odt,
    output wire [0:0] b_bank_b_emif_mem_mem_reset_n,
    inout wire [7:0] b_bank_b_emif_mem_mem_dqs,
    inout wire [7:0] b_bank_b_emif_mem_mem_dqs_n,
    inout wire [63:0] b_bank_b_emif_mem_mem_dq,
    inout wire [7:0] b_bank_b_emif_mem_mem_dbi_n,
    input wire memory_run,
    input wire a_awvalid,
    output wire a_awready,
    input wire [63:0] a_awaddr,
    input wire [6:0] a_awid,
    input wire a_wvalid,
    output wire a_wready,
    input wire [255:0] a_wdata,
    input wire [31:0] a_wstrb,
    output wire a_bvalid,
    input wire a_bready,
    output wire [1:0] a_bresp,
    output wire [6:0] a_bid,
    input wire a_arvalid,
    output wire a_arready,
    input wire [63:0] a_araddr,
    input wire [7:0] a_arlen,
    input wire [6:0] a_arid,
    output wire a_rvalid,
    input wire a_rready,
    output wire a_rlast,
    output wire [1:0] a_rresp,
    output wire [6:0] a_rid,
    output wire [255:0] a_rdata,
    output wire a_memory_clk,
    output wire a_memory_reset_n,
    output wire a_memory_ready,
    output wire a_cal_failed,
    output wire a_idle,
    input wire b_awvalid,
    output wire b_awready,
    input wire [63:0] b_awaddr,
    input wire [6:0] b_awid,
    input wire b_wvalid,
    output wire b_wready,
    input wire [255:0] b_wdata,
    input wire [31:0] b_wstrb,
    output wire b_bvalid,
    input wire b_bready,
    output wire [1:0] b_bresp,
    output wire [6:0] b_bid,
    input wire b_arvalid,
    output wire b_arready,
    input wire [63:0] b_araddr,
    input wire [7:0] b_arlen,
    input wire [6:0] b_arid,
    output wire b_rvalid,
    input wire b_rready,
    output wire b_rlast,
    output wire [1:0] b_rresp,
    output wire [6:0] b_rid,
    output wire [255:0] b_rdata,
    output wire b_memory_clk,
    output wire b_memory_reset_n,
    output wire b_memory_ready,
    output wire b_cal_failed,
    output wire b_idle
);
    logic [16:0] pll_startup = '0;
    wire a_pll_locked;
    always_ff @(posedge clk_125m)
        if (!(&pll_startup)) pll_startup <= pll_startup + 1'b1;
    memory_ref_iopll pll (
        .refclk(clk_125m), .rst(!(&pll_startup)), .outclk_0(a_clock_feedback), .locked(a_pll_locked)
    );

    wire a_reference_ready, a_cal_success;
    wire a_bridge_idle, a_read_buffer_empty, a_address_buffer_empty;
    wire a_address_ready, a_bridge_arvalid, a_bridge_arready;
    wire [63:0] a_bridge_araddr;
    wire [7:0] a_bridge_arlen;
    wire [6:0] a_bridge_arid;
    wire a_bridge_rvalid, a_bridge_rready, a_bridge_rlast;
    wire [1:0] a_bridge_rresp;
    wire [6:0] a_bridge_rid;
    wire [255:0] a_bridge_rdata;
    assign a_memory_ready = a_memory_reset_n && a_cal_success && !a_cal_failed;
    wire [255:0] a_amm_writedata;
    wire [255:0] a_amm_readdata;
    wire [24:0] a_amm_address;
    wire [31:0] a_amm_byteenable;
    wire [6:0] a_amm_burstcount;
    wire a_amm_ready;
    wire a_amm_readdatavalid;
    wire a_amm_read;
    wire a_amm_write;
    wire a_command_read, a_command_write, a_command_ready;
    wire a_command_valid, a_command_empty, a_launch_write, a_launch_ready;
    wire [24:0] a_command_address;
    wire [255:0] a_command_data;
    wire [31:0] a_command_byteenable;
    wire [6:0] a_command_burst;
    hawkeye_ddr_ref_ready a_clock_check (
        .clk_125m(clk_125m),
        .reference_clk(a_memory_ref_clock),
        .source_locked(a_pll_locked),
        .reference_ready(a_reference_ready)
    );
    ed_bank_a_bank_b_emif bank_a_emif (
        .global_reset_n(a_reference_ready && memory_run),
        .pll_ref_clk(a_memory_ref_clock),
        .oct_rzqin(a_bank_b_emif_oct_oct_rzqin),
        .local_cal_success(a_cal_success),
        .local_cal_fail(a_cal_failed),
        .emif_usr_reset_n(a_memory_reset_n),
        .emif_usr_clk(a_memory_clk),
        .mem_ck(a_bank_b_emif_mem_mem_ck),
        .mem_ck_n(a_bank_b_emif_mem_mem_ck_n),
        .mem_a(a_bank_b_emif_mem_mem_a),
        .mem_act_n(a_bank_b_emif_mem_mem_act_n),
        .mem_ba(a_bank_b_emif_mem_mem_ba),
        .mem_bg(a_bank_b_emif_mem_mem_bg),
        .mem_cke(a_bank_b_emif_mem_mem_cke),
        .mem_cs_n(a_bank_b_emif_mem_mem_cs_n),
        .mem_odt(a_bank_b_emif_mem_mem_odt),
        .mem_reset_n(a_bank_b_emif_mem_mem_reset_n),
        .mem_dqs(a_bank_b_emif_mem_mem_dqs),
        .mem_dqs_n(a_bank_b_emif_mem_mem_dqs_n),
        .mem_dq(a_bank_b_emif_mem_mem_dq),
        .mem_dbi_n(a_bank_b_emif_mem_mem_dbi_n),
        .amm_writedata_0(a_amm_writedata),
        .amm_readdata_0(a_amm_readdata),
        .amm_address_0(a_amm_address),
        .amm_byteenable_0(a_amm_byteenable),
        .amm_burstcount_0(a_amm_burstcount),
        .amm_ready_0(a_amm_ready),
        .amm_readdatavalid_0(a_amm_readdatavalid),
        .amm_read_0(a_amm_read),
        .amm_write_0(a_amm_write)
    );
    hawkeye_emif_batch #(.ACCEPT_W_DURING_FLUSH(1'b1), .PIPELINE_VERIFY(1'b1), .MEM_WIDTH(256), .MEM_ADDR_WIDTH(25), .BANK_BASE(64'h0000000000000000), .RANGE_SIZE(64'h0300_0000), .READ_CHUNK(1), .DEPTH(16), .READ_WINDOW(16), .INTERLEAVE_READS(1'b1)) a_bridge (
        .clk(a_memory_clk),
        .reset_n(a_memory_reset_n),
        .calibrated(a_memory_ready),
        .idle(a_bridge_idle),
        .awvalid(a_awvalid),
        .awready(a_awready),
        .awaddr(a_awaddr),
        .awid(a_awid),
        .wvalid(a_wvalid),
        .wready(a_wready),
        .wdata(a_wdata),
        .wstrb(a_wstrb),
        .bvalid(a_bvalid),
        .bready(a_bready),
        .bresp(a_bresp),
        .bid(a_bid),
        .arvalid(a_bridge_arvalid),
        .arready(a_bridge_arready),
        .araddr(a_bridge_araddr),
        .arlen(a_bridge_arlen),
        .arid(a_bridge_arid),
        .rvalid(a_bridge_rvalid),
        .rready(a_bridge_rready),
        .rlast(a_bridge_rlast),
        .rresp(a_bridge_rresp),
        .rid(a_bridge_rid),
        .rdata(a_bridge_rdata),
        .amm_writedata(a_command_data),
        .amm_readdata(a_amm_readdata),
        .amm_address(a_command_address),
        .amm_byteenable(a_command_byteenable),
        .amm_burstcount(a_command_burst),
        .amm_ready(a_command_ready),
        .amm_readdatavalid(a_amm_readdatavalid),
        .amm_read(a_command_read),
        .amm_write(a_command_write)
    );

    // Accept commands only while the bank is calibrated. A queued request
    // owns its address and ID until the same-clock bridge accepts it.
    assign a_arready = a_memory_ready && a_address_ready;
    hawkeye_pr_read_buffer #(.WIDTH(79)) a_address_buffer (
        .clk(a_memory_clk), .reset_n(a_memory_reset_n),
        .input_valid(a_memory_ready && a_arvalid), .input_ready(a_address_ready),
        .input_payload({a_araddr, a_arlen, a_arid}),
        .output_valid(a_bridge_arvalid), .output_ready(a_bridge_arready),
        .output_payload({a_bridge_araddr, a_bridge_arlen, a_bridge_arid}),
        .empty(a_address_buffer_empty)
    );

    // Registered free space keeps native HMC ready out of the bridge's
    // command counters. Reads and writes share a single ordered command queue.
    hawkeye_pr_read_buffer #(.WIDTH(321), .PARITY_STORAGE(1'b1), .PREFILL_FREE_SLOT(1'b1)) a_native_commands (
        .clk(a_memory_clk), .reset_n(a_memory_reset_n),
        .input_valid(a_command_read || a_command_write), .input_ready(a_command_ready),
        .input_payload({a_command_write, a_command_address, a_command_data,
                        a_command_byteenable, a_command_burst}),
        .output_valid(a_command_valid), .output_ready(a_launch_ready),
        .output_payload({a_launch_write, a_amm_address, a_amm_writedata, a_amm_byteenable, a_amm_burstcount}),
        .empty(a_command_empty)
    );
    hawkeye_native_launch_gate a_native_permit (
        .clk(a_memory_clk), .calibrated(a_memory_ready),
        .command_valid(a_command_valid), .command_write(a_launch_write), .native_ready(a_amm_ready),
        .command_ready(a_launch_ready), .native_read(a_amm_read), .native_write(a_amm_write)
    );
    assign a_idle = a_command_empty && a_address_buffer_empty && a_bridge_idle && a_read_buffer_empty;
    hawkeye_pr_read_buffer #(.PARITY_STORAGE(1'b1)) a_read_buffer (
        .clk(a_memory_clk), .reset_n(a_memory_reset_n),
        .input_valid(a_bridge_rvalid), .input_ready(a_bridge_rready),
        .input_payload({a_bridge_rlast, a_bridge_rresp, a_bridge_rid, a_bridge_rdata}),
        .output_valid(a_rvalid), .output_ready(a_rready),
        .output_payload({a_rlast, a_rresp, a_rid, a_rdata}),
        .empty(a_read_buffer_empty)
    );

    wire b_reference_ready, b_cal_success;
    wire b_bridge_idle, b_read_buffer_empty;
    wire b_bridge_rvalid, b_bridge_rready, b_bridge_rlast;
    wire [1:0] b_bridge_rresp;
    wire [6:0] b_bridge_rid;
    wire [255:0] b_bridge_rdata;
    assign b_memory_ready = b_memory_reset_n && b_cal_success && !b_cal_failed;
    wire [511:0] b_amm_writedata;
    wire [511:0] b_amm_readdata;
    wire [25:0] b_amm_address;
    wire [63:0] b_amm_byteenable;
    wire [6:0] b_amm_burstcount;
    wire b_amm_ready;
    wire b_amm_readdatavalid;
    wire b_amm_read;
    wire b_amm_write;
    hawkeye_ddr_ref_ready b_clock_check (
        .clk_125m(clk_125m),
        .reference_clk(b_memory_ref_clock),
        .source_locked(1'b1),
        .reference_ready(b_reference_ready)
    );
    ed_synth_bank_b_emif bank_b_emif (
        .global_reset_n(b_reference_ready && memory_run),
        .pll_ref_clk(b_memory_ref_clock),
        .oct_rzqin(b_bank_b_emif_oct_oct_rzqin),
        .local_cal_success(b_cal_success),
        .local_cal_fail(b_cal_failed),
        .emif_usr_reset_n(b_memory_reset_n),
        .emif_usr_clk(b_memory_clk),
        .mem_ck(b_bank_b_emif_mem_mem_ck),
        .mem_ck_n(b_bank_b_emif_mem_mem_ck_n),
        .mem_a(b_bank_b_emif_mem_mem_a),
        .mem_act_n(b_bank_b_emif_mem_mem_act_n),
        .mem_ba(b_bank_b_emif_mem_mem_ba),
        .mem_bg(b_bank_b_emif_mem_mem_bg),
        .mem_cke(b_bank_b_emif_mem_mem_cke),
        .mem_cs_n(b_bank_b_emif_mem_mem_cs_n),
        .mem_odt(b_bank_b_emif_mem_mem_odt),
        .mem_reset_n(b_bank_b_emif_mem_mem_reset_n),
        .mem_dqs(b_bank_b_emif_mem_mem_dqs),
        .mem_dqs_n(b_bank_b_emif_mem_mem_dqs_n),
        .mem_dq(b_bank_b_emif_mem_mem_dq),
        .mem_dbi_n(b_bank_b_emif_mem_mem_dbi_n),
        .amm_writedata_0(b_amm_writedata),
        .amm_readdata_0(b_amm_readdata),
        .amm_address_0(b_amm_address),
        .amm_byteenable_0(b_amm_byteenable),
        .amm_burstcount_0(b_amm_burstcount),
        .amm_ready_0(b_amm_ready),
        .amm_readdatavalid_0(b_amm_readdatavalid),
        .amm_read_0(b_amm_read),
        .amm_write_0(b_amm_write)
    );
    if (BANK_B_TRAFFIC) begin : bank_b_active
        hawkeye_emif_batch #(.MEM_WIDTH(512), .MEM_ADDR_WIDTH(26), .BANK_BASE(64'h0000000040000000), .RANGE_SIZE(64'h0300_0000), .READ_CHUNK(1), .DEPTH(8), .READ_WINDOW(16), .INTERLEAVE_READS(1'b1)) b_bridge (
            .clk(b_memory_clk),
            .reset_n(b_memory_reset_n),
            .calibrated(b_memory_ready),
            .idle(b_bridge_idle),
            .awvalid(b_awvalid),
            .awready(b_awready),
            .awaddr(b_awaddr),
            .awid(b_awid),
            .wvalid(b_wvalid),
            .wready(b_wready),
            .wdata(b_wdata),
            .wstrb(b_wstrb),
            .bvalid(b_bvalid),
            .bready(b_bready),
            .bresp(b_bresp),
            .bid(b_bid),
            .arvalid(b_arvalid),
            .arready(b_arready),
            .araddr(b_araddr),
            .arlen(b_arlen),
            .arid(b_arid),
            .rvalid(b_bridge_rvalid),
            .rready(b_bridge_rready),
            .rlast(b_bridge_rlast),
            .rresp(b_bridge_rresp),
            .rid(b_bridge_rid),
            .rdata(b_bridge_rdata),
            .amm_writedata(b_amm_writedata),
            .amm_readdata(b_amm_readdata),
            .amm_address(b_amm_address),
            .amm_byteenable(b_amm_byteenable),
            .amm_burstcount(b_amm_burstcount),
            .amm_ready(b_amm_ready),
            .amm_readdatavalid(b_amm_readdatavalid),
            .amm_read(b_amm_read),
            .amm_write(b_amm_write)
        );
        // Keep the bank owned until all buffered AXI read responses retire.
        assign b_idle = b_bridge_idle && b_read_buffer_empty;
        hawkeye_pr_read_buffer #(.WIDTH(266)) b_read_buffer (
            .clk(b_memory_clk), .reset_n(b_memory_reset_n),
            .input_valid(b_bridge_rvalid), .input_ready(b_bridge_rready),
            .input_payload({b_bridge_rlast, b_bridge_rresp, b_bridge_rid, b_bridge_rdata}),
            .output_valid(b_rvalid), .output_ready(b_rready),
            .output_payload({b_rlast, b_rresp, b_rid, b_rdata}),
            .empty(b_read_buffer_empty)
        );
    end else begin : bank_b_calibration_only
        // The memory IP, external pins and calibration remain active. The
        // application port explicitly accepts no transfers in this shell.
        assign {b_awready, b_wready, b_bvalid, b_bresp, b_bid, b_arready,
                b_rvalid, b_rlast, b_rresp, b_rid, b_rdata} = '0;
        assign {b_amm_read, b_amm_write, b_amm_address, b_amm_writedata,
                b_amm_byteenable, b_amm_burstcount} = '0;
        assign b_idle = b_memory_ready;
    end
endmodule

// A native memory command may advance only while the launch interface is
// calibrated. Loss disables both the hard-IP request and queue advance;
// recovery re-enables both on the same clock-local permit.
module hawkeye_native_launch_gate (
    input  logic clk,
    input  logic calibrated,
    input  logic command_valid,
    input  logic command_write,
    input  logic native_ready,
    output logic command_ready,
    output logic native_read,
    output logic native_write
);
    (* preserve *) logic [1:0] launch_permit;

    always_ff @(posedge clk or negedge calibrated) begin
        if (!calibrated)
            launch_permit <= 2'b00;
        else
            launch_permit <= {launch_permit[0], 1'b1};
    end

    assign command_ready = launch_permit[1] && native_ready;
    assign native_read = launch_permit[1] && command_valid && !command_write;
    assign native_write = launch_permit[1] && command_valid && command_write;
endmodule
