`timescale 1ns/1ps

module bank_a_pio_grant_case #(
    parameter bit REGISTERED = 0
) (
    input logic clk,
    output logic done = 0,
    output int checked_commands = 0,
    output int checked_refills = 0,
    output int checked_reset = 0
);
    import hawkeye_mem_pkg::*;
    logic reset_n = 0;
    logic bridge_idle = 0, request_valid = 0, request_write = 0, response_ready = 0;
    logic request_ready, response_valid, response_error;
    logic [63:0] request_address = 0;
    logic [31:0] request_data = 0, response_data;
    mem_request_t persona_request = '0, bridge_request;
    mem_response_t persona_response, bridge_response = '0;

    if (REGISTERED) begin : staged
        hawkeye_host_emif_port #(.REGISTER_PIO_GRANT(1'b1)) dut (.*);
    end else begin : control
        hawkeye_host_emif_port_control dut (.*);
    end

    task automatic tick;
        @(posedge clk);
        #1;
    endtask

    task automatic check_persona;
        #1;
        if (bridge_request !== persona_request || persona_response !== bridge_response || response_valid)
            $fatal(1, "PIO grant changed persona traffic or leaked a host response");
    endtask

    task automatic persona_refill(input int index);
        // One accepted R last and one fresh AR on the same edge, while a
        // PIO offer and either DDR occupancy or a new persona request block it.
        persona_request.arvalid = 1;
        persona_request.araddr = 64'h0001_0000 + 32 * 64'(index);
        persona_request.arlen = 8'(index % 3);
        persona_request.arid = 7'(index);
        persona_request.rready = 1;
        bridge_response.arready = 1;
        bridge_response.rvalid = 1;
        bridge_response.rid = 7'(index - 1);
        bridge_response.rdata = {8{32'(index)}};
        bridge_response.rlast = 1;
        check_persona();
        if (request_ready) $fatal(1, "PIO took priority over a persona refill");
        tick();
        checked_refills++;
        persona_request = '0;
        bridge_response = '0;
    endtask

    task automatic grant(input logic [63:0] address, input logic write_op, input logic [31:0] data,
                         input int busy_cycles, input bit exercise_contention);
        bridge_idle = 0;
        request_address = address;
        request_write = write_op;
        request_data = data;
        request_valid = 1;
        for (int step = 0; step < busy_cycles; step++) begin
            if (exercise_contention && step < 2) persona_refill(step + busy_cycles);
            check_persona();
            if (request_ready) $fatal(1, "PIO admission used a stale DDR idle indication");
            tick();
        end
        if (exercise_contention) begin
            bridge_idle = 1;
            persona_refill(busy_cycles + 2);
            // Show an idle cycle replaced by new downstream occupancy before
            // granting. The grant relies on current, not delayed, idle.
            bridge_idle = 0;
            check_persona();
            if (request_ready) $fatal(1, "PIO admission ignored renewed downstream occupancy");
            tick();
        end
        bridge_idle = 1;
        check_persona();
        if (!request_ready) $fatal(1, "Eligible PIO request was not granted on the first edge");
        tick();
        request_valid = 0;
        request_address = ~address;
        request_write = !write_op;
        request_data = ~data;
        bridge_idle = 0;

        // A fresh persona offer immediately after grant must remain blocked.
        persona_request = '0;
        persona_request.arvalid = 1;
        persona_request.araddr = 64'hdeadcafe;
        #1;
        if (request_ready || persona_response !== '0)
            $fatal(1, "Persona or PIO was admitted during host ownership");
        if (REGISTERED) begin
            if (bridge_request !== '0 || response_valid)
                $fatal(1, "The launch boundary dispatched on the original grant edge");
            tick();
        end
    endtask

    task automatic reply(input logic [31:0] data, input bit has_error, input int hold_cycles);
        // Exercise backpressure from the PIO CDC response sink.
        repeat (hold_cycles + 1) begin
            if (!response_valid || response_error !== has_error || response_data !== data ||
                bridge_request !== '0 || persona_response !== '0 || request_ready)
                $fatal(1, "Wrong or unstable PIO reply under backpressure");
            tick();
        end
        response_ready = 1;
        tick();
        response_ready = 0;
        bridge_idle = 1;
        check_persona();
        if (request_ready) $fatal(1, "Held persona offer lost priority after PIO retirement");
        persona_request = '0;
        #1;
        if (!request_ready) $fatal(1, "PIO failed to re-open after reply and persona drain");
        checked_commands++;
    endtask

    task automatic read_word(input int lane, input int fault);
        logic [255:0] word;
        logic [63:0] address;
        address = 64'h8000 + (32 * 64'(lane)) + (256 * 64'(fault));
        for (int i = 0; i < 8; i++) word[i*32 +: 32] = 32'h01020300 + 32'(8 * lane + i);
        grant(address + 4 * 64'(lane), 0, 32'hbad0_beef, (lane % 4) + 2, 1);
        repeat ((lane % 4) + 1) begin
            if (!bridge_request.arvalid || bridge_request.araddr !== address || bridge_request.arid !== 7'h7f ||
                bridge_request.arlen !== 0 || bridge_request.rready || response_valid)
                $fatal(1, "PIO AR tuple changed under DDR stall");
            tick();
        end
        bridge_response.arready = 1;
        tick();
        bridge_response = '0;
        repeat ((lane % 3) + 1) begin
            if (bridge_request.arvalid || !bridge_request.rready || response_valid)
                $fatal(1, "PIO read published before the accepted R");
            tick();
        end
        bridge_response.rvalid = 1;
        bridge_response.rid = fault == 1 ? 7'h11 : 7'h7f;
        bridge_response.rresp = fault == 2 ? 2'b10 : 2'b00;
        bridge_response.rlast = fault != 3;
        bridge_response.rdata = word;
        tick();
        bridge_response = '0;
        reply(word[lane*32 +: 32], fault != 0, lane % 5);
    endtask

    task automatic write_word(input int lane);
        logic [31:0] datum;
        logic [63:0] address;
        address = 64'h9000 + 32 * 64'(lane);
        datum = 32'hc0de_cafe ^ 32'(lane * 799);
        grant(address + 4 * 64'(lane), 1, datum, (lane % 4) + 2, 1);
        repeat (2) begin
            if (!bridge_request.awvalid || !bridge_request.wvalid || bridge_request.awaddr !== address ||
                bridge_request.awid !== 7'h7f || bridge_request.wdata !== (256'(datum) << (32 * lane)) ||
                bridge_request.wstrb !== (32'hf << (4 * lane)) || bridge_request.bready || response_valid)
                $fatal(1, "PIO AW/W tuple changed under DDR stall");
            tick();
        end
        bridge_response.awready = (lane % 2) == 0;
        bridge_response.wready = !bridge_response.awready;
        tick();
        bridge_response = '0;
        repeat (3) begin
            if (bridge_request.awvalid !== ((lane % 2) != 0) ||
                bridge_request.wvalid !== ((lane % 2) == 0) || bridge_request.bready || response_valid)
                $fatal(1, "PIO lost the unpaired AW/W half or replayed the accepted half");
            tick();
        end
        bridge_response.awready = (lane % 2) != 0;
        bridge_response.wready = !bridge_response.awready;
        tick();
        bridge_response = '0;
        repeat (3) begin
            if (bridge_request.awvalid || bridge_request.wvalid || !bridge_request.bready || response_valid)
                $fatal(1, "PIO write published before the accepted B");
            tick();
        end
        bridge_response.bvalid = 1;
        bridge_response.bid = lane == 6 ? 7'h12 : 7'h7f;
        bridge_response.bresp = lane == 7 ? 2'b10 : 2'b00;
        tick();
        bridge_response = '0;
        reply(0, lane >= 6, lane % 3);
    endtask

    task automatic reset_in_flight(input bit after_launch);
        if (after_launch) begin
            grant(64'h1004, 0, '0, 1, 0);
            bridge_response.arready = 1;
            tick();
            if (!bridge_request.rready) $fatal(1, "Reset witness did not get to WAIT_R");
        end else begin
            bridge_idle = 1;
            request_address = 64'h1004;
            request_valid = 1;
            #1;
            if (!request_ready) $fatal(1, "Reset witness did not get its grant");
            tick();
            if (REGISTERED && (bridge_request !== '0 || response_valid))
                $fatal(1, "Reset witness did not get to buffered LAUNCH");
        end
        reset_n = 0;
        persona_request = '0;
        bridge_response = '0;
        request_valid = 0;
        bridge_idle = 0;
        repeat (2) begin
            tick();
            if (bridge_request !== '0 || response_valid || request_ready)
                $fatal(1, "Reset replayed a granted request or produced a stale PIO reply");
        end
        reset_n = 1;
        bridge_idle = 1;
        check_persona();
        if (!request_ready) $fatal(1, "Reset failed to release PIO ownership");
        tick();
        checked_reset++;
    endtask

    initial begin
        repeat (3) tick();
        reset_n = 1;
        for (int lane = 0; lane < 8; lane++) begin
            read_word(lane, lane % 4);
            write_word(lane);
        end
        grant(64'h1003, 1, 32'hf00d, 3, 1);
        reply(0, 1, 2);
        reset_in_flight(0);
        reset_in_flight(1);
        read_word(7, 0);
        done = 1;
    end
endmodule

module bank_a_pio_grant_tb;
    logic clk = 0;
    wire [1:0] done;
    wire int checked_commands [2], checked_refills [2], checked_reset [2];
    always #2.5 clk = !clk;

    for (genvar port = 0; port < 2; port++) begin : ports
        bank_a_pio_grant_case #(.REGISTERED(port == 1)) testcase (
            .clk, .done(done[port]), .checked_commands(checked_commands[port]),
            .checked_refills(checked_refills[port]), .checked_reset(checked_reset[port])
        );
    end

    initial begin
        wait (&done);
        for (int port = 0; port < 2; port++)
            if (checked_commands[port] != 18 || checked_refills[port] != 54 || checked_reset[port] != 2)
                $fatal(1, "Directed coverage mismatch on port %0d", port);
        $display("P4_BANK_A_PIO_GRANT_PASS commands_per_port=18 persona_refills_per_port=54 reset_cases_per_port=2 pio_launch_additional_cycles=1");
        $finish;
    end

    initial begin
        #15000;
        $fatal(1, "Timed out waiting for Bank A PIO grant cases");
    end
endmodule
