`timescale 1ns/1ps
module mailbox_capture_case #(parameter logic [1:0] ACTIVE = 2'b01)(output logic done = 0);
    import hawkeye_frame_pkg::*;
    localparam logic [63:0] STRIDE = 64'h4000_0000;
    localparam logic [63:0] INPUT_LIMIT = 64'h0080_0000;
    localparam logic [63:0] OUTPUT_OFFSET = 64'h00b4_0000;
    logic clk = 0;
    always #4 clk = ~clk;
    logic reset_n = 0, request_valid = 0, request_write = 0;
    logic [7:0] request_address = 0;
    logic [31:0] request_data = 0;
    logic response_ready = 0, swap_ready = 1;
    logic [31:0] generation = 1, running_persona_id = 1;
    logic [3:0] control_state = 0;
    logic [2:0] control_status = 0, last_pr_status = 0, failure_reason = 0;
    logic isolated = 0;
    logic [1:0] stream_reset_ready = 2'b11, stream_reset_done = 0;
    logic [1:0][31:0] stream_epoch = 0;
    logic [1:0] command_ready = 2'b11, input_available = 2'b11, completion_valid = 0;
    localparam frame_tag_t LEASE_TAG = {32'h101,32'h202,32'h303};
    localparam frame_completion_t LEASE = '{tag:LEASE_TAG, status:FRAME_OK, output_length:32'd5, default:'0};
    wire [1:0][$bits(frame_completion_t)-1:0] completion = {LEASE, LEASE};
    logic image_start_valid = 0, image_abort = 0, image_word_ready = 0;
    logic [31:0] image_persona_id = 2;
    logic memory_request_ready = 0, memory_response_valid = 0, memory_response_error = 0;
    logic [31:0] memory_response_data = 0;

    typedef struct packed {
        logic request_ready, response_valid, response_error;
        logic [31:0] response_data;
        logic swap_valid;
        logic [255:0] swap_base_id;
        logic [31:0] swap_interface_version, swap_persona_id;
        logic swap_image_verified;
        logic [1:0] stream_reset_valid;
        logic [1:0][$bits(frame_command_t)-1:0] command;
        logic [1:0] command_valid, completion_ready, output_release_valid;
        logic [1:0][$bits(frame_tag_t)-1:0] output_release_tag;
        logic image_start_ready, image_idle, image_error, image_word_valid;
        logic [31:0] image_word_data;
        logic image_word_last;
        logic memory_request_valid, memory_request_write, memory_request_bank, memory_response_ready, host_idle;
    } observation_t;
    observation_t ref_obs, got;
    logic [63:0] ref_address, got_address;
    logic [31:0] ref_data, got_data;
    int cycles = 0, accepted = 0, responses = 0, memory_transfers = 0;
    int blocked = 0, swaps = 0, image_words = 0, inactive_payload_changes = 0;

`define OBS(o,address,data) \
    .request_ready(o.request_ready), .response_valid(o.response_valid), \
    .response_error(o.response_error), .response_data(o.response_data), \
    .swap_valid(o.swap_valid), .swap_base_id(o.swap_base_id), \
    .swap_interface_version(o.swap_interface_version), .swap_persona_id(o.swap_persona_id), \
    .swap_image_verified(o.swap_image_verified), .stream_reset_valid(o.stream_reset_valid), \
    .command(o.command), .command_valid(o.command_valid), .completion_ready(o.completion_ready), \
    .output_release_valid(o.output_release_valid), .output_release_tag(o.output_release_tag), \
    .image_start_ready(o.image_start_ready), .image_idle(o.image_idle), .image_error(o.image_error), \
    .image_word_valid(o.image_word_valid), .image_word_data(o.image_word_data), .image_word_last(o.image_word_last), \
    .memory_request_valid(o.memory_request_valid), .memory_request_write(o.memory_request_write), \
    .memory_request_bank(o.memory_request_bank), .memory_request_address(address), .memory_request_data(data), \
    .memory_response_ready(o.memory_response_ready), .host_idle(o.host_idle)

    hawkeye_control_mailbox_reference #(.ACTIVE_STREAMS(ACTIVE)) reference (
        `OBS(ref_obs,ref_address,ref_data), .*
    );
    hawkeye_control_mailbox #(.ACTIVE_STREAMS(ACTIVE)) candidate (
        `OBS(got,got_address,got_data), .*
    );
`undef OBS

    always @(posedge clk) begin
        if (reset_n) begin
            if (request_valid && got.request_ready) accepted++;
            if (request_valid && !got.request_ready) blocked++;
            if (response_ready && got.response_valid) responses++;
            if (memory_request_ready && got.memory_request_valid) memory_transfers++;
            if (swap_ready && got.swap_valid) swaps++;
            if (image_word_ready && got.image_word_valid) image_words++;
        end
        #0.1;
        cycles++;
        if (got !== ref_obs) $fatal(1, "mailbox controls/response differ ACTIVE=%b cycle=%0d", ACTIVE, cycles);
        if ({got_address, got_data} !== {ref_address, ref_data}) begin
            if (got.memory_request_valid) $fatal(1,"valid DDR offer differs ACTIVE=%b cycle=%0d", ACTIVE, cycles);
            if (reset_n) inactive_payload_changes++;
        end
    end

    task automatic step;
        @(posedge clk);
        #1;
    endtask

    task automatic offer(input logic write, input logic [7:0] address, input logic [31:0] data);
        if (!got.request_ready) $fatal(1, "expected free host mailbox");
        request_write = write;
        request_address = address;
        request_data = data;
        request_valid = 1;
        step();
        request_valid = 0;
    endtask

    task automatic response(input logic error, input logic [31:0] data, input int stall);
        for (int n = 0; n <= stall; n++) begin
            if (!got.response_valid || got.response_error !== error || got.response_data !== data)
                $fatal(1, "unexpected immediate response ACTIVE=%b CSR=%h data=%h error=%b", ACTIVE,
                       request_address, got.response_data, got.response_error);
            if (n < stall) step();
        end
        response_ready = 1;
        step();
        response_ready = 0;
    endtask

    task automatic csr(input logic write, input logic [7:0] address, input logic [31:0] data,
                       input logic error = 0, input logic [31:0] reply = 0);
        offer(write,address,data);
        response(error,reply,2);
    endtask

    task automatic pointer(input logic [63:0] address);
        csr(1,8'h70,address[31:0]);
        csr(1,8'h71,address[63:32]);
    endtask

    task automatic memory(input logic write, input logic [63:0] address, input logic [31:0] data,
                          input logic allowed, input logic reply_error = 0);
        pointer(address);
        offer(write,8'h72,data);
        if (!allowed) begin
            if (got.memory_request_valid || !got.host_idle) $fatal(1, "rejected request leaked to DDR");
            response(1,0,2);
        end else begin
            for (int n=0; n<4; n++) begin
                if (!got.memory_request_valid || got.response_valid || got.host_idle || got.request_ready ||
                    got.memory_request_write !== write || got.memory_request_bank !== (address >= STRIDE) ||
                    got_address !== address || got_data !== data)
                    $fatal(1, "wrong held DDR offer ACTIVE=%b address=%h", ACTIVE, address);
                request_valid = 1;
                request_address = 8'h00;
                request_data = data ^ 32'(n);
                step();
            end
            request_valid = 0;
            memory_request_ready = 1;
            step();
            memory_request_ready = 0;
            if (!got.memory_response_ready || got.memory_request_valid || got.response_valid)
                $fatal(1, "wrong DDR wait cycle");
            repeat (2) step();
            memory_response_error = reply_error;
            memory_response_data = 32'hab516e87;
            memory_response_valid = 1;
            step();
            memory_response_valid = 0;
            response(reply_error,32'hab516e87,3);
        end
        if (allowed && !reply_error) address += 4;
        csr(0,8'h70,0,0,address[31:0]);
        csr(0,8'h71,0,0,address[63:32]);
    endtask

    task automatic lease(input int lane);
        completion_valid[lane] = 1;
        step();
        offer(1,8'h62 + 8'(lane),0);
        if (!got.completion_ready[lane] || got.output_release_tag[lane] !== LEASE_TAG)
            $fatal(1,"wrong lease pop or tag valid %b ready %b expected %h tag %h error %b field %h",
                   completion_valid, got.completion_ready, LEASE_TAG, got.output_release_tag[lane], got.response_error,
                   candidate.completion_fields[lane]);
        completion_valid[lane] = 0;
        response(0,0,1);
    endtask

    initial begin
        localparam int LANE = ACTIVE[0] ? 0 : 1;
        localparam logic [63:0] BANK = ACTIVE[0] ? 64'd0 : STRIDE;
        repeat (4) step();
        reset_n = 1;
        step();
        csr(0,8'h00,0,0,32'h48534331);
        memory(1,BANK+64'h40,32'ha5b79c31,1);
        memory(1,BANK+INPUT_LIMIT-4,32'ha5b79c42,1,1);
        memory(1,BANK+INPUT_LIMIT,32'h87218700,0);
        memory(1,BANK+3,32'h8362c493,0);
        memory(1,64'hffff_ffff_ffff_fffc,32'h1d23209b,0);
        memory(1,STRIDE,32'hdc492728,ACTIVE[1]);
        memory(0,BANK+OUTPUT_OFFSET,32'hb1acca55,0);
        input_available[LANE] = 0;
        memory(1,BANK+64'h30,32'hb1acca56,0);
        input_available[LANE] = 1;
        isolated = 1;
        memory(1,BANK+64'h30,32'hb1acca56,0);
        isolated = 0;
        csr(1,8'h60+8'(LANE),0);
        lease(LANE);
        memory(1,BANK+64'h30,32'hb1acca57,0);
        memory(0,BANK+OUTPUT_OFFSET,32'hb1acca58,1);
        memory(0,BANK+OUTPUT_OFFSET+4,32'hb1acca59,1,1);
        memory(0,BANK+OUTPUT_OFFSET+8,32'hb1acca60,0);
        offer(1,8'h64+8'(LANE),0);
        if (!got.output_release_valid[LANE]) $fatal(1, "expected exact lease release cycle");
        response(0,0,1);
        memory(0,BANK+OUTPUT_OFFSET,32'hb1acca61,0);
        csr(1,8'h66+8'(LANE),0);

        for (int n=0; n<8; n++) csr(1,8'h10+8'(n),32'habcd1234 ^ 32'(n));
        csr(1,8'h18,1);
        csr(1,8'h19,2);
        swap_ready = 0;
        csr(1,8'h1a,3,1);
        swap_ready = 1;
        offer(1,8'h1a,3);
        swap_ready = 0;
        if (!got.swap_valid || !got.swap_image_verified || got.swap_persona_id != 2 || got.swap_interface_version != 1)
            $fatal(1,"wrong swap commit boundary");
        response(0,0,3);
        swap_ready = 1;
        step();
        swap_ready = 0;
        image_start_valid = 1;
        step();
        image_start_valid = 0;
        csr(1,8'h1b,32'h0011aabb);
        if (!got.image_word_valid || got.image_word_last || got.image_word_data != 32'h0011aabb)
            $fatal(1,"wrong first PR word");
        csr(1,8'h1b,32'h22334455,1);
        image_word_ready = 1;
        step();
        image_word_ready = 0;
        csr(1,8'h1c,32'heeffccee);
        if (!got.image_word_valid || !got.image_word_last || got.image_word_data != 32'heeffccee)
            $fatal(1,"wrong last PR word");
        image_word_ready = 1;
        step();
        image_word_ready = 0;
        if (!got.image_idle) $fatal(1,"last PR word did not retire");
        image_start_valid = 1;
        step();
        image_start_valid = 0;
        csr(1,8'h1b,32'h123456ab);
        image_abort = 1;
        step();
        image_abort = 0;
        if (!got.image_idle) $fatal(1,"image abort did not drain");
        generation = 2;
        running_persona_id = 2;
        csr(0,8'h01,0,0,2);
        csr(0,8'h02,0,0,2);
        if (accepted != responses || swaps != 1 || image_words != 2 || blocked == 0 || inactive_payload_changes == 0)
            $fatal(1, "insufficient differential coverage ACTIVE=%b", ACTIVE);
        $display("MAILBOX_CAPTURE_CYCLE_MATCH active=%b cycles=%0d requests=%0d responses=%0d transfers=%0d blocked=%0d swaps=%0d pr_words=%0d", ACTIVE, cycles, accepted, responses, memory_transfers, blocked, swaps, image_words);
        done = 1;
    end
endmodule

module mailbox_capture_tb;
    wire a_done, dual_done, b_done;
    mailbox_capture_case #(.ACTIVE(2'b01)) single_a(a_done);
    mailbox_capture_case #(.ACTIVE(2'b11)) dual(dual_done);
    mailbox_capture_case #(.ACTIVE(2'b10)) single_b(b_done);
    initial begin
        wait(a_done && dual_done && b_done);
        $display("MAILBOX_CAPTURE_PROOF_PASS modes=3");
        $finish;
    end
    initial begin
        #50000;
        $fatal(1,"mailbox comparison timed out");
    end
endmodule
