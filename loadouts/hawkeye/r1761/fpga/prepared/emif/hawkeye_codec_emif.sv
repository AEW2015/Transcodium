module hawkeye_codec_emif #(
    parameter bit BANK_B_TRAFFIC = 1'b1
) (
    input hawkeye_mem_pkg::mem_request_t scratch_req[2],
    output hawkeye_mem_pkg::mem_response_t scratch_rsp[2],
    output wire scratch_ready, scratch_idle, scratch_fault,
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
    input wire memory_run, boot_test_own,
    output wire [1:0] boot_refs, boot_tested, boot_test_fault,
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

    wire a_reference_ready, a_cal_success, a_guard_fault;
    wire a_bridge_idle, a_read_buffer_empty, a_address_buffer_empty, a_write_return_empty;
    wire a_bridge_bvalid, a_bridge_bready;
    wire [1:0] a_bridge_bresp;
    wire [6:0] a_bridge_bid;
    wire a_address_ready, a_bridge_arvalid, a_bridge_arready;
    wire [63:0] a_bridge_araddr;
    wire [7:0] a_bridge_arlen;
    wire [6:0] a_bridge_arid;
    wire a_bridge_rvalid, a_bridge_rready, a_bridge_rlast;
    wire [1:0] a_bridge_rresp;
    wire [6:0] a_bridge_rid;
    wire [255:0] a_bridge_rdata;
    assign a_memory_ready = !a_guard_fault && a_memory_reset_n && a_cal_success && !a_cal_failed;
    // Keep the hard PHY reset's setup path off the local command flow control.
    // Assert immediately and release on the first Bank A user-clock edge.
    (* preserve *) logic a_native_reset_n;
    wire a_native_calibrated = a_native_reset_n && a_cal_success && !a_cal_failed;
    wire a_command_space, a_launch_spill;
    assign a_command_ready = a_command_space && !a_launch_spill;
    always_ff @(posedge a_memory_clk or negedge a_memory_reset_n) begin
        if (!a_memory_reset_n) a_native_reset_n <= 1'b0;
        else a_native_reset_n <= 1'b1;
    end
    wire [255:0] a_amm_writedata;
    wire [255:0] a_amm_readdata;
    wire [24:0] a_amm_address;
    wire [31:0] a_amm_byteenable;
    wire [6:0] a_amm_burstcount;
    wire a_amm_ready;
    wire a_amm_readdatavalid;
    wire a_amm_read;
    wire a_amm_write;
    wire [255:0] a_normal_data;
    wire [24:0] a_normal_address;
    wire [31:0] a_normal_enable;
    wire [6:0] a_normal_burst;
    wire a_normal_read, a_normal_write, a_normal_ready, a_normal_read_valid;
    assign boot_refs[0] = a_reference_ready;
    hawkeye_boot_ddr_port #(.DATA_WIDTH(256), .ADDR_WIDTH(25)) a_boot_port (
        .clk(a_memory_clk), .reset_n(a_memory_reset_n), .calibrated(a_cal_success),
        .boot_test_own, .normal_read(a_normal_read), .normal_write(a_normal_write),
        .normal_address(a_normal_address), .normal_data(a_normal_data),
        .normal_enable(a_normal_enable), .normal_burst(a_normal_burst),
        .read(a_amm_read), .write(a_amm_write), .address(a_amm_address),
        .data(a_amm_writedata), .enable(a_amm_byteenable), .burst(a_amm_burstcount),
        .ready(a_amm_ready), .read_valid(a_amm_readdatavalid), .read_data(a_amm_readdata),
        .normal_ready(a_normal_ready), .normal_read_valid(a_normal_read_valid),
        .pass(boot_tested[0]), .fault(boot_test_fault[0])
    );
    wire a_command_read, a_command_write, a_command_ready;
    wire a_command_valid, a_command_empty, a_launch_write;
    wire a_launch_ready, a_launch_empty;
    wire [319:0] a_launch_payload;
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
    m6_stream_bank #(.MEM_WIDTH(256), .MEM_ADDR_WIDTH(25), .BANK_BASE(64'h0000000000000000), .RANGE_SIZE(64'h0700_0000), .READ_CHUNK(1), .DEPTH(32), .READ_WINDOW(32), .INTERLEAVE_READS(1'b1)) a_bridge (
        .clk(a_memory_clk),
        .reset_n(a_native_reset_n),
        .calibrated(a_native_calibrated),
        .idle(a_bridge_idle),.fault(a_guard_fault),
        .awvalid(a_awvalid),
        .awready(a_awready),
        .awaddr(a_awaddr),
        .awid(a_awid),
        .wvalid(a_wvalid),
        .wready(a_wready),
        .wdata(a_wdata),
        .wstrb(a_wstrb),
        .bvalid(a_bridge_bvalid),
        .bready(a_bridge_bready),
        .bresp(a_bridge_bresp),
        .bid(a_bridge_bid),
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
        .amm_readdatavalid(a_normal_read_valid),
        .amm_read(a_command_read),
        .amm_write(a_command_write)
    );

    // Accept commands only while the bank is calibrated. A queued request
    // owns its address and ID until the same-clock bridge accepts it.
    wire a_address_online = a_native_calibrated && !a_guard_fault;
    assign a_arready = a_address_online && a_address_ready;
    hawkeye_pr_read_buffer #(.WIDTH(79), .PARITY_STORAGE(1'b1), .CAPTURE_IDLE_DATA(1'b1)) a_address_buffer (
        .clk(a_memory_clk), .reset_n(a_native_reset_n),
        .input_valid(a_address_online && a_arvalid), .input_ready(a_address_ready),
        .input_payload({a_araddr, a_arlen, a_arid}),
        .output_valid(a_bridge_arvalid), .output_ready(a_bridge_arready),
        .output_payload({a_bridge_araddr, a_bridge_arlen, a_bridge_arid}),
        .empty(a_address_buffer_empty)
    );

    // Registered free space keeps native HMC ready out of the bridge's
    // command counters. Reads and writes share a single ordered command queue.
    hawkeye_pr_read_buffer #(.WIDTH(321), .PARITY_STORAGE(1'b1), .CAPTURE_IDLE_DATA(1'b1)) a_native_commands (
        .clk(a_memory_clk), .reset_n(a_native_reset_n),
        .input_valid((a_command_read || a_command_write) && !a_launch_spill),
        .input_ready(a_command_space),
        .input_payload({a_command_write, a_command_address, a_command_data,
                        a_command_byteenable, a_command_burst}),
        .output_valid(a_command_valid), .output_ready(a_launch_ready),
        .output_payload({a_launch_write, a_launch_payload}),
        .empty(a_command_empty)
    );
    hawkeye_emif_registered_launch a_hmc_launch (
        .clk(a_memory_clk), .reset_n(a_native_reset_n), .calibrated(a_native_calibrated && !a_guard_fault),
        .command_valid(a_command_valid), .command_write(a_launch_write),
        .command_payload(a_launch_payload), .command_ready(a_launch_ready),
        .hmc_ready(a_normal_ready), .hmc_read(a_normal_read), .hmc_write(a_normal_write),
        .hmc_payload({a_normal_address, a_normal_data, a_normal_enable, a_normal_burst}),
        .empty(a_launch_empty), .spill_occupied(a_launch_spill)
    );
    // End the bridge's response-table read before the downstream arbiters
    // use BID to select a credit and decide whether to admit a new command.
    hawkeye_pr_read_buffer #(.WIDTH(9), .PARITY_STORAGE(1'b1), .CAPTURE_IDLE_DATA(1'b1)) a_write_return (
        .clk(a_memory_clk), .reset_n(a_native_reset_n),
        .input_valid(a_bridge_bvalid), .input_ready(a_bridge_bready),
        .input_payload({a_bridge_bresp, a_bridge_bid}),
        .output_valid(a_bvalid), .output_ready(a_bready),
        .output_payload({a_bresp, a_bid}), .empty(a_write_return_empty)
    );

    assign a_idle = a_launch_empty && a_command_empty && a_address_buffer_empty &&
                    a_bridge_idle && a_read_buffer_empty && a_write_return_empty;
    hawkeye_pr_read_buffer #(.PARITY_STORAGE(1'b1), .REGISTER_OUTPUT(1'b1)) a_read_buffer (
        .clk(a_memory_clk), .reset_n(a_native_reset_n),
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
    wire [511:0] b_normal_data;
    wire [25:0] b_normal_address;
    wire [63:0] b_normal_enable;
    wire [6:0] b_normal_burst;
    wire b_normal_read, b_normal_write, b_normal_ready, b_normal_read_valid;
    assign boot_refs[1] = b_reference_ready;
    hawkeye_boot_ddr_port #(.DATA_WIDTH(512), .ADDR_WIDTH(26)) b_boot_port (
        .clk(b_memory_clk), .reset_n(b_memory_reset_n), .calibrated(b_cal_success),
        .boot_test_own, .normal_read(b_normal_read), .normal_write(b_normal_write),
        .normal_address(b_normal_address), .normal_data(b_normal_data),
        .normal_enable(b_normal_enable), .normal_burst(b_normal_burst),
        .read(b_amm_read), .write(b_amm_write), .address(b_amm_address),
        .data(b_amm_writedata), .enable(b_amm_byteenable), .burst(b_amm_burstcount),
        .ready(b_amm_ready), .read_valid(b_amm_readdatavalid), .read_data(b_amm_readdata),
        .normal_ready(b_normal_ready), .normal_read_valid(b_normal_read_valid),
        .pass(boot_tested[1]), .fault(boot_test_fault[1])
    );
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
    assign {b_awready, b_wready, b_bvalid, b_bresp, b_bid, b_arready,
            b_rvalid, b_rlast, b_rresp, b_rid, b_rdata} = '0;
    initial assert (!BANK_B_TRAFFIC);
    wire pack_enable=1'b1;
    scratch38_bank scratch (
        .a_clk(a_memory_clk),.b_clk(b_memory_clk),.a_reset_n(a_memory_reset_n),
        .b_reset_n(b_memory_reset_n),.b_ready(b_memory_ready),.pack_enable,
        .req(scratch_req),.rsp(scratch_rsp),.ready(scratch_ready),.idle(scratch_idle),.fault(scratch_fault),
        .amm_read(b_normal_read),.amm_write(b_normal_write),.amm_address(b_normal_address),
        .amm_byteenable(b_normal_enable),.amm_writedata(b_normal_data),
        .amm_burstcount(b_normal_burst),.amm_ready(b_normal_ready),
        .amm_readdatavalid(b_normal_read_valid),.amm_readdata(b_amm_readdata));
    assign b_idle = b_memory_ready;
endmodule

// verilator lint_off DECLFILENAME
// Keep native read/write strobes local to the hard memory controller.
module hawkeye_emif_registered_launch #(
    parameter int WIDTH = 320
) (
    input  logic clk,
    input  logic reset_n,
    input  logic calibrated,
    input  logic command_valid,
    input  logic command_write,
    input  logic [WIDTH-1:0] command_payload,
    output logic command_ready,
    input  logic hmc_ready,
    output logic hmc_read,
    output logic hmc_write,
    output logic [WIDTH-1:0] hmc_payload,
    output logic empty,
    output logic spill_occupied
);
    logic read_pending, write_pending, spill_write;
    logic [WIDTH-1:0] spill_payload;
    (* preserve, dont_retime *) logic calibrated_for_admission;
    wire launch_empty = !read_pending && !write_pending;
    wire advance_launch = launch_empty || (calibrated && hmc_ready);
    wire accept_command = command_valid && command_ready;

    assign empty = launch_empty && !spill_occupied;
    assign command_ready = reset_n && calibrated_for_admission && !spill_occupied && (launch_empty || hmc_ready);
    assign hmc_read = calibrated && read_pending;
    assign hmc_write = calibrated && write_pending;

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            calibrated_for_admission <= 1'b0;
            read_pending <= 1'b0;
            write_pending <= 1'b0;
            spill_occupied <= 1'b0;
        end else begin
            calibrated_for_admission <= calibrated;
            if (advance_launch) begin
                read_pending <= spill_occupied ? !spill_write : accept_command && !command_write;
                write_pending <= spill_occupied ? spill_write : accept_command && command_write;
                spill_occupied <= 1'b0;
            end else if (accept_command) begin
                // A just-lost calibration can prevent retirement after the
                // local FIFO already offered a replacement. Keep both owners.
                spill_occupied <= 1'b1;
            end
        end
    end

    always_ff @(posedge clk) begin
        if (advance_launch && spill_occupied)
            hmc_payload <= spill_payload;
        else if (advance_launch && accept_command)
            hmc_payload <= command_payload;
        // Predict the spill contents while the entry is free. Only the
        // registered occupancy bit publishes a command. No HMC ready signal
        // drives these 321 enables, and a stalled owned entry is immutable.
        if (!spill_occupied)
            {spill_write, spill_payload} <= {command_write, command_payload};
    end
endmodule
// verilator lint_on DECLFILENAME
