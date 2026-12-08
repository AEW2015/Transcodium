`timescale 1ns/1ps
module pio_reply_equivalence_tb;
    import hawkeye_mem_pkg::*;
    logic clk = 0;
    always #2 clk = !clk;

    logic reset_n = 0, bridge_idle = 1, request_valid = 0, request_write = 0, response_ready = 0;
    logic [63:0] request_address = 0;
    logic [31:0] request_data = 0;
    mem_request_t persona_request = '0;
    mem_response_t bridge_response = '0;
    wire [1:0] request_ready, response_valid, response_error;
    wire [31:0] response_data[2];
    mem_response_t persona_response[2];
    mem_request_t bridge_request[2];
    int cycles = 0, valid_cycles = 0, setup_reads = 0, errors = 0, writes = 0, blocked = 0;
    logic [31:0] random_state = 32'hba5eb411;

    hawkeye_host_emif_port_reference reference (
        .request_ready(request_ready[0]),.response_valid(response_valid[0]),.response_error(response_error[0]),
        .response_data(response_data[0]),.persona_response(persona_response[0]),.bridge_request(bridge_request[0]),.*
    );
    hawkeye_host_emif_port trial (
        .request_ready(request_ready[1]),.response_valid(response_valid[1]),.response_error(response_error[1]),
        .response_data(response_data[1]),.persona_response(persona_response[1]),.bridge_request(bridge_request[1]),.*
    );

    always @(posedge clk) begin
        #0.1;
        cycles++;
        if ({request_ready[0],response_valid[0],response_error[0],response_data[0],
             bridge_request[0],persona_response[0]} !==
            {request_ready[1],response_valid[1],response_error[1],response_data[1],
             bridge_request[1],persona_response[1]})
            $fatal(1, "Bank A host/Pio output diverged at cycle %d", cycles);
        if (response_valid[1]) valid_cycles++;
        if (request_valid && !request_ready[1]) blocked++;
    end

    task automatic step;
        @(posedge clk);
        #1;
    endtask

    task automatic submit(input logic [63:0] address, input bit write_flag);
        request_address = address;
        request_write = write_flag;
        request_data = 32'hce31a72b ^ address[31:0];
        request_valid = 1;
        #0.1;
        if (!request_ready[0]) $fatal(1, "Expected PIO request admission");
        step();
        request_valid = 0;
    endtask

    task automatic receive(input logic [31:0] expected, input bit error, input int stall);
        for (int cycle = 0; cycle <= stall; cycle++) begin
            if (response_valid[1] !== 1'b1 || response_error[1] !== error || response_data[1] !== expected)
                $fatal(1, "Read, write or fault response differs");
            bridge_response.rdata = ~bridge_response.rdata;
            persona_request.arvalid = 1;
            bridge_idle = 0;
            step();
        end
        response_ready = 1;
        step();
        response_ready = 0;
        persona_request = '0;
        bridge_idle = 1;
        #0.1;
        if (response_valid[1] || response_data[1] !== expected)
            $fatal(1, "Read snapshot should still match even with response-valid low");
        if (error) errors++;
    endtask

    task automatic read_lane(input int lane, input int error_code);
        logic [31:0] expected;
        submit(64'h4000 + 64'(4 * lane), 0);
        if (response_data[1] !== 32'd0) $fatal(1, "A subsequent admission must clear the old response data");
        if (!bridge_request[1].arvalid || bridge_request[1].araddr != 64'h4000 ||
            bridge_request[1].arid != 7'h7f) $fatal(1, "Unexpected host AR");
        repeat (4) step();
        bridge_response.arready = 1;
        step();
        bridge_response.arready = 0;
        bridge_response.rdata = 256'd111;
        repeat (3) step();
        for (int word = 0; word < 8; word++)
            bridge_response.rdata[32*word+:32] = 32'h83112200 ^ word ^ (32'(lane) << 12);
        expected = bridge_response.rdata[32*lane+:32];
        bridge_response.rvalid = 1;
        bridge_response.rid = error_code == 1 ? 7'h7e : 7'h7f;
        bridge_response.rresp = error_code == 2 ? 2'd2 : 0;
        bridge_response.rlast = error_code != 3;
        step();
        bridge_response = '0;
        receive(expected,error_code != 0,3);
        setup_reads++;
    endtask

    task automatic write_lane(input int lane, input bit fail_write);
        submit(64'h5000 + 64'(4 * lane), 1);
        if (!bridge_request[1].awvalid || !bridge_request[1].wvalid ||
            bridge_request[1].wstrb != 32'(15 << (4*lane))) $fatal(1, "Unexpected host AW/W mask");
        if (lane[0]) bridge_response.wready = 1;
        else bridge_response.awready = 1;
        step();
        bridge_response = '0;
        repeat (3) step();
        if (lane[0]) bridge_response.awready = 1;
        else bridge_response.wready = 1;
        step();
        bridge_response = '0;
        bridge_response.bvalid = 1;
        bridge_response.bid = 7'h7f;
        bridge_response.bresp = fail_write ? 2'd2 : 2'd0;
        step();
        bridge_response = '0;
        receive(0,fail_write,2);
        writes++;
    endtask

    initial begin
        repeat (3) step();
        reset_n = 1;
        for (int lane = 0; lane < 8; lane++) begin
            request_valid = 1;
            bridge_idle = 0;
            persona_request.arvalid = 1;
            persona_request.araddr = 64'hf000 | 64'(lane);
            bridge_response.arready = 1;
            repeat (3) step();
            if (request_ready[1] || bridge_request[1] !== persona_request)
                $fatal(1, "PIO took ownership from the active persona");
            bridge_idle = 1;
            repeat (2) step();
            if (request_ready[1]) $fatal(1, "PIO bypassed a pending persona AR");
            persona_request = '0;
            bridge_response = '0;
            request_valid = 0;
            read_lane(lane,lane < 3 ? lane + 1 : 0);
            write_lane(lane, lane == 6);
        end
        submit(64'h4002, 0);
        receive(0,1,9);
        submit(64'h4000, 0);
        bridge_response.arready = 1;
        step();
        bridge_response.arready = 0;
        reset_n = 0;
        step();
        reset_n = 1;
        read_lane(7,0);
        for (int index = 0; index < 512; index++) begin
            random_state = {random_state[30:0], random_state[31] ^ random_state[21] ^
                                                 random_state[1] ^ random_state[0]};
            request_valid = random_state[0];
            request_write = random_state[1];
            request_address = {32'd0,random_state};
            request_data = ~random_state;
            persona_request.arvalid = random_state[2];
            bridge_idle = random_state[3];
            response_ready = random_state[4];
            bridge_response.arready = random_state[5];
            bridge_response.rvalid = random_state[6];
            bridge_response.rlast = random_state[7];
            bridge_response.rid = 7'h7f;
            bridge_response.rdata = {8{random_state}};
            bridge_response.bvalid = random_state[8];
            bridge_response.bid = 7'h7f;
            bridge_response.awready = random_state[9];
            bridge_response.wready = random_state[10];
            reset_n = index % 41 != 40;
            step();
        end
        if (setup_reads != 9 || writes != 8 || errors != 5 || blocked < 60 || valid_cycles < 80 || cycles < 720)
            $fatal(1, "Coverage lost");
        $display("PIO_REPLY_SPLIT_DIFF_PASS cycles=%0d read_lanes=%0d writes=%0d errors=%0d stalled_request_cycles=%0d valid_cycles=%0d",
                 cycles,setup_reads,writes,errors,blocked,valid_cycles);
        $finish;
    end

    initial begin
        #20000;
        $fatal(1, "PIO response checker timed out");
    end
endmodule
