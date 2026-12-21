`timescale 1ns/1ps

module pio_read_capture_tb;
    import hawkeye_mem_pkg::*;
    logic clk = 0, reset_n = 0;
    always #2.5 clk = ~clk;

    logic bridge_idle = 1, request_valid = 0, request_write = 0, response_ready = 0;
    logic [63:0] address = 0;
    logic [31:0] data = 0;
    logic [1:0] request_ready, response_valid, response_error;
    wire [31:0] response_data [2];
    mem_request_t persona_request = '0;
    mem_response_t memory_response = '0;
    wire mem_response_t persona_out [2];
    wire mem_request_t memory_out [2];

    hawkeye_host_emif_port_previous reference_port (
        .clk, .reset_n, .bridge_idle, .request_valid, .request_ready(request_ready[0]), .request_write,
        .request_address(address), .request_data(data), .response_valid(response_valid[0]), .response_ready,
        .response_error(response_error[0]), .response_data(response_data[0]), .persona_request,
        .persona_response(persona_out[0]), .bridge_request(memory_out[0]), .bridge_response(memory_response)
    );
    hawkeye_host_emif_port #(.PIPELINE_PIO_READ(1'b1), .CAPTURE_PIO_OFFER(1'b1)) staged_port (
        .clk, .reset_n, .bridge_idle, .request_valid, .request_ready(request_ready[1]), .request_write,
        .request_address(address), .request_data(data), .response_valid(response_valid[1]), .response_ready,
        .response_error(response_error[1]), .response_data(response_data[1]), .persona_request,
        .persona_response(persona_out[1]), .bridge_request(memory_out[1]), .bridge_response(memory_response)
    );

    task automatic tick;
        @(posedge clk);
        #1;
    endtask

    task automatic issue(input logic [63:0] addr, input logic write_transaction);
        @(negedge clk);
        request_valid = 1;
        address = addr;
        request_write = write_transaction;
        #1;
        if (request_ready !== 2'b11) $fatal(1, "PIO request admission differs");
        tick();
        @(negedge clk);
        request_valid = 0;
        address = ~addr;
    endtask

    task automatic release_reply(input logic [31:0] expected_data, input logic expected_error, input int hold_cycles);
        repeat (hold_cycles + 1) begin
            if (response_valid !== 2'b11 || response_error !== {2{expected_error}} ||
                response_data[0] !== expected_data || response_data[1] !== expected_data || request_ready !== 0)
                $fatal(1, "Reply tuple changed or released ownership early");
            tick();
        end
        @(negedge clk);
        response_ready = 1;
        tick();
        if (request_ready !== 2'b11 || response_valid !== 0) $fatal(1, "PIO reply did not retire");
        @(negedge clk);
        response_ready = 0;
    endtask

    task automatic read_lane(input int index, input int lane, input int fault);
        logic [255:0] sample;
        logic [63:0] word_address;
        word_address = 64'h5000 + (index * 32);
        for (int j = 0; j < 8; j++) sample[j*32 +: 32] = 32'hc0ded000 ^ (index * 181) ^ (j * 73);
        issue(word_address + (lane * 4), 0);
        repeat (1 + (index % 3)) begin
            tick();
            if (memory_out[0] !== memory_out[1] || !memory_out[1].arvalid ||
                memory_out[1].araddr !== word_address || memory_out[1].arid !== 7'h7f)
                $fatal(1, "AR changed while stalled");
        end
        @(negedge clk);
        memory_response.arready = 1;
        tick();
        @(negedge clk);
        memory_response.arready = 0;
        repeat (index % 4) begin
            memory_response.rdata = ~sample;
            tick();
            @(negedge clk);
            if (response_valid !== 0 || memory_out[0] !== memory_out[1] || !memory_out[1].rready)
                $fatal(1, "R was accepted without validity or stopped waiting early");
        end
        memory_response.rdata = sample;
        memory_response.rid = fault == 1 ? 7'h16 : 7'h7f;
        memory_response.rresp = fault == 2 ? 2'b10 : 2'b00;
        memory_response.rlast = fault != 3;
        memory_response.rvalid = 1;
        tick();
        if (response_valid !== 2'b01 || memory_out[0] !== memory_out[1] || memory_out[1].rready)
            $fatal(1, "Only the staged PIO reply may be one cycle later than the shared R handshake");
        @(negedge clk);
        memory_response = '0;
        memory_response.rdata = ~sample;
        tick();
        release_reply(sample[lane*32 +: 32], fault != 0, index % 5);
    endtask

    task automatic write_lane(input int lane);
        @(negedge clk);
        data = 32'h21ff580a + lane;
        issue(64'h8f20 + (lane * 4), 1);
        tick();
        if (memory_out[0] !== memory_out[1] || !memory_out[1].awvalid || !memory_out[1].wvalid ||
            memory_out[1].awaddr !== 64'h8f20 || memory_out[1].wdata !== (256'(data) << (lane * 32)) ||
            memory_out[1].wstrb !== (32'hf << (lane * 4))) $fatal(1, "Legacy PIO write changed");
        @(negedge clk);
        memory_response.wready = 1;
        tick();
        @(negedge clk);
        memory_response.wready = 0;
        memory_response.awready = 1;
        tick();
        @(negedge clk);
        memory_response = '0;
        memory_response.bvalid = 1;
        memory_response.bid = 7'h7f;
        tick();
        memory_response = '0;
        release_reply(0, 0, 1);
    endtask

    initial begin
        repeat (4) tick();
        @(negedge clk);
        reset_n = 1;
        persona_request.arvalid = 1;
        persona_request.araddr = 64'h243280;
        persona_request.rready = 1;
        memory_response.arready = 1;
        memory_response.rvalid = 1;
        memory_response.rdata = '1;
        tick();
        if (request_ready !== 0 || memory_out[0] !== persona_request || memory_out[1] !== persona_request ||
            persona_out[0] !== memory_response || persona_out[1] !== memory_response)
            $fatal(1, "Persona arbitration or cycle-exact datapath changed");
        @(negedge clk);
        persona_request = '0;
        memory_response = '0;
        bridge_idle = 0;
        request_valid = 1;
        address = 64'h4321;
        data = 32'ha53680fe;
        persona_request.arvalid = 1;
        persona_request.araddr = 64'h9b60;
        repeat (7) begin
            tick();
            if (request_ready !== 0 || response_valid !== 0 || memory_out[0] !== persona_request ||
                memory_out[1] !== persona_request || staged_port.address !== address ||
                staged_port.value !== data)
                $fatal(1, "Held PIO offer stole the bridge or lost its stable tuple");
        end
        @(negedge clk);
        persona_request = '0;
        bridge_idle = 1;
        tick();
        @(negedge clk);
        request_valid = 0;
        address = '1;
        data = '1;
        release_reply(0, 1, 1);

        for (int index = 0; index < 96; index++) read_lane(index, index % 8, (index / 8) % 4);
        for (int lane = 0; lane < 8; lane++) write_lane(lane);
        issue(64'hf01, 0);
        release_reply(0, 1, 1);

        issue(64'h100, 0);
        @(negedge clk);
        memory_response.arready = 1;
        tick();
        @(negedge clk);
        memory_response = '0;
        memory_response.rvalid = 1;
        memory_response.rid = 7'h7f;
        memory_response.rlast = 1;
        tick();
        @(negedge clk);
        reset_n = 0;
        memory_response = '0;
        tick();
        @(negedge clk);
        reset_n = 1;
        tick();
        if (response_valid !== 0 || request_ready !== 2'b11) $fatal(1, "Reset leaked a staged PIO reply");
        read_lane(177, 5, 0);
        $display("PIO_READ_CAPTURE_PASS reads=97 writes=8 rejects=2 bridge_busy_offer=1 reset_flush=1 unsupported_tuples=72 added_read_cycles=1");
        $finish;
    end

    initial begin
        #20_000;
        $fatal(1, "PIO capture test timed out");
    end
endmodule
