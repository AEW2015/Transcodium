// Cross paired AW/W beats and ordered write fences between PCIe and EMIF.
// Assert reset for both FIFO domains together and release them locally.
module hawkeye_dma_write_cdc (
    input logic core_clk, memory_clk, reset_n,
    input hawkeye_mem_pkg::mem_request_t core_request,
    output hawkeye_mem_pkg::mem_response_t core_response,
    output hawkeye_mem_pkg::mem_request_t memory_request,
    input hawkeye_mem_pkg::mem_response_t memory_response
);
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [1:0] core_reset = 0, memory_reset = 0;
    always_ff @(posedge core_clk or negedge reset_n) begin
        if (!reset_n) core_reset <= 0;
        else core_reset <= {core_reset[0], 1'b1};
    end
    always_ff @(posedge memory_clk or negedge reset_n) begin
        if (!reset_n) memory_reset <= 0;
        else memory_reset <= {memory_reset[0], 1'b1};
    end

    logic core_write_ready, write_valid, write_pop;
    logic [358:0] write_word;
    logic fifo_fence_valid, core_fence_valid, memory_fence_ready;
    logic [8:0] fifo_fence_word, core_fence_word;
    wire fence_space = !core_fence_valid || core_request.bready;
    logic memory_aw_sent, memory_w_sent;
    wire aw_transfer = memory_request.awvalid && memory_response.awready;
    wire w_transfer = memory_request.wvalid && memory_response.wready;
    assign write_pop = (memory_aw_sent || aw_transfer) && (memory_w_sent || w_transfer);

    native_stream_async_fifo #(.WIDTH(359), .DEPTH(8)) writes (
        .w_clk(core_clk), .w_reset_n(core_reset[1]),
        .w_valid(core_request.awvalid && core_request.wvalid), .w_ready(core_write_ready),
        .w_data({core_request.awaddr, core_request.awid, core_request.wdata, core_request.wstrb}),
        .w_credits(), .w_all_returned(), .r_clk(memory_clk), .r_reset_n(memory_reset[1]),
        .r_valid(write_valid), .r_ready(write_pop), .r_data(write_word), .r_available()
    );
    native_stream_async_fifo #(.WIDTH(9), .DEPTH(8)) fences (
        .w_clk(memory_clk), .w_reset_n(memory_reset[1]),
        .w_valid(memory_response.bvalid), .w_ready(memory_fence_ready),
        .w_data({memory_response.bid, memory_response.bresp}), .w_credits(), .w_all_returned(),
        .r_clk(core_clk), .r_reset_n(core_reset[1]), .r_valid(fifo_fence_valid),
        .r_ready(fence_space), .r_data(fifo_fence_word), .r_available()
    );

    // Retiming the return keeps the FIFO RAM output off the request state path.
    // A consumed response can be replaced on the same clock.
    always_ff @(posedge core_clk or negedge core_reset[1]) begin
        if (!core_reset[1]) begin
            core_fence_valid <= 0;
            core_fence_word <= '0;
        end else if (fence_space) begin
            core_fence_valid <= fifo_fence_valid;
            if (fifo_fence_valid)
                core_fence_word <= fifo_fence_word;
        end
    end

    always_comb begin
        core_response = '0;
        core_response.awready = core_write_ready && core_request.wvalid;
        core_response.wready = core_write_ready && core_request.awvalid;
        core_response.bvalid = core_fence_valid;
        {core_response.bid, core_response.bresp} = core_fence_word;
        memory_request = '0;
        memory_request.awvalid = write_valid && !memory_aw_sent;
        memory_request.wvalid = write_valid && !memory_w_sent;
        {memory_request.awaddr, memory_request.awid, memory_request.wdata, memory_request.wstrb} = write_word;
        memory_request.bready = memory_fence_ready;
    end

    always_ff @(posedge memory_clk or negedge memory_reset[1]) begin
        if (!memory_reset[1]) begin
            memory_aw_sent <= 0;
            memory_w_sent <= 0;
        end else if (write_pop) begin
            memory_aw_sent <= 0;
            memory_w_sent <= 0;
        end else begin
            memory_aw_sent <= memory_aw_sent || aw_transfer;
            memory_w_sent <= memory_w_sent || w_transfer;
        end
    end
endmodule
