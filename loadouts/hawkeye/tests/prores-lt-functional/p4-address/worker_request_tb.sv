`timescale 1ns/1ps
module worker_request_tb;
    localparam int PACKET_BYTES = 1_722_088;
    typedef struct packed {
        logic start_ready;
        logic mem_req_valid;
        logic [23:0] mem_req_offset;
        logic [3:0] mem_req_bytes;
        logic mem_rsp_ready;
        logic pixel_valid;
        logic [1:0] pixel_plane;
        logic [11:0] pixel_x, pixel_y;
        logic [79:0] pixels;
        logic [15:0] pixel_slice;
        logic pixel_slice_last;
        logic done_valid;
        logic [4:0] done_status;
    } outputs_t;

    logic clk = 0, rst = 1, start_valid = 0, force_hold = 0;
    always #2.5 clk = !clk;
    logic mem_req_ready, mem_rsp_valid = 0, pixel_ready;
    logic [63:0] mem_rsp_data = 0;
    outputs_t actual, reference;
    logic [7:0] packet [PACKET_BYTES];
    int cycles = 0, reads = 0, parser_stalls = 0, payload_stalls = 0, pixels = 0;
    int restart_reads;
    logic prior_stall = 0;
    logic [27:0] stalled_offer;
    string packet_path;

    assign mem_req_ready = !force_hold && cycles % 7 >= 3;
    assign pixel_ready = cycles % 11 >= 2;

    prores_frame_decode_worker #(.OVERLAP(1), .WORKER_INDEX(1)) dut (
        .clk, .rst, .start_valid, .start_ready(actual.start_ready), .frame_bytes(24'(PACKET_BYTES)),
        .mem_req_valid(actual.mem_req_valid), .mem_req_ready, .mem_req_offset(actual.mem_req_offset),
        .mem_req_bytes(actual.mem_req_bytes), .mem_rsp_valid, .mem_rsp_ready(actual.mem_rsp_ready), .mem_rsp_data,
        .mem_rsp_error(1'b0), .pixel_valid(actual.pixel_valid), .pixel_ready, .pixel_plane(actual.pixel_plane),
        .pixel_x(actual.pixel_x), .pixel_y(actual.pixel_y), .pixels(actual.pixels), .pixel_slice(actual.pixel_slice),
        .pixel_slice_last(actual.pixel_slice_last), .done_valid(actual.done_valid), .done_ready(1'b1),
        .done_status(actual.done_status)
    );
    prores_frame_decode_worker_control #(.OVERLAP(1), .WORKER_INDEX(1)) control (
        .clk, .rst, .start_valid, .start_ready(reference.start_ready), .frame_bytes(24'(PACKET_BYTES)),
        .mem_req_valid(reference.mem_req_valid), .mem_req_ready, .mem_req_offset(reference.mem_req_offset),
        .mem_req_bytes(reference.mem_req_bytes), .mem_rsp_valid, .mem_rsp_ready(reference.mem_rsp_ready), .mem_rsp_data,
        .mem_rsp_error(1'b0), .pixel_valid(reference.pixel_valid), .pixel_ready, .pixel_plane(reference.pixel_plane),
        .pixel_x(reference.pixel_x), .pixel_y(reference.pixel_y), .pixels(reference.pixels),
        .pixel_slice(reference.pixel_slice), .pixel_slice_last(reference.pixel_slice_last),
        .done_valid(reference.done_valid), .done_ready(1'b1), .done_status(reference.done_status)
    );

    function automatic logic [63:0] response(input int address, input int length);
        response = 0;
        for (int index = 0; index < length; index++) response[8*index +: 8] = packet[address+index];
    endfunction

    always @(posedge clk) begin
        if (rst) begin
            mem_rsp_valid <= 0;
            prior_stall <= 0;
        end else begin
            cycles <= cycles + 1;
            if ({actual.start_ready, actual.mem_req_valid, actual.mem_rsp_ready, actual.pixel_valid, actual.done_valid} !==
                {reference.start_ready, reference.mem_req_valid, reference.mem_rsp_ready, reference.pixel_valid,
                 reference.done_valid})
                $fatal(1, "worker handshake differs at cycle %0d", cycles);
            if (actual.mem_req_valid && ({actual.mem_req_offset, actual.mem_req_bytes, dut.request_is_parser} !==
                {reference.mem_req_offset, reference.mem_req_bytes, control.request_is_parser}))
                $fatal(1, "worker request differs at cycle %0d", cycles);
            if (actual.pixel_valid && ({actual.pixel_plane, actual.pixel_x, actual.pixel_y, actual.pixels,
                actual.pixel_slice, actual.pixel_slice_last} !== {reference.pixel_plane, reference.pixel_x,
                reference.pixel_y, reference.pixels, reference.pixel_slice, reference.pixel_slice_last}))
                $fatal(1, "worker pixels differ at cycle %0d", cycles);
            if (actual.done_valid && actual.done_status !== reference.done_status)
                $fatal(1, "worker completion differs at cycle %0d", cycles);

            if (prior_stall && (!actual.mem_req_valid || {actual.mem_req_offset, actual.mem_req_bytes} !== stalled_offer))
                $fatal(1, "stalled request lost its offset or byte count");
            prior_stall <= actual.mem_req_valid && !mem_req_ready;
            if (actual.mem_req_valid && !mem_req_ready) begin
                stalled_offer <= {actual.mem_req_offset, actual.mem_req_bytes};
                if (dut.request_is_parser) parser_stalls <= parser_stalls + 1;
                else payload_stalls <= payload_stalls + 1;
            end
            if (actual.pixel_valid && pixel_ready) pixels <= pixels + 1;
            if (mem_rsp_valid && actual.mem_rsp_ready) mem_rsp_valid <= 0;
            if (actual.mem_req_valid && mem_req_ready) begin
                if (mem_rsp_valid || actual.mem_req_bytes == 0 || actual.mem_req_bytes > 8 ||
                    int'(actual.mem_req_offset) + int'(actual.mem_req_bytes) > PACKET_BYTES)
                    $fatal(1, "invalid decoder worker memory request");
                mem_rsp_data <= response(int'(actual.mem_req_offset), int'(actual.mem_req_bytes));
                mem_rsp_valid <= 1;
                reads <= reads + 1;
            end
        end
    end

    task automatic step;
        @(posedge clk);
        @(negedge clk);
    endtask

    task automatic restart;
        rst = 1;
        start_valid = 0;
        force_hold = 0;
        step();
        rst = 0;
        #1;
        if (!actual.start_ready || actual.mem_req_valid || actual.mem_rsp_ready || actual.pixel_valid || actual.done_valid)
            $fatal(1, "reset exposed a stale held request or worker result");
        start_valid = 1;
        step();
        start_valid = 0;
    endtask

    initial begin
        if (!$value$plusargs("packet=%s", packet_path)) $fatal(1, "missing original camera packet");
        $readmemh(packet_path, packet);
        @(negedge clk);
        restart();
        while (reads < 1500 || parser_stalls < 16 || payload_stalls < 16 || pixels < 20) step();
        force_hold = 1;
        while (!dut.request_held) step();
        repeat (4) step();
        restart_reads = reads;
        restart();
        while (reads - restart_reads < 300) step();
        $display("P4_WORKER_REQUEST_PASS cycles=%0d reads=%0d parser_stalls=%0d payload_stalls=%0d pixel_beats=%0d reset_held=1",
                 cycles, reads, parser_stalls, payload_stalls, pixels);
        $finish;
    end

    initial begin
        #600000;
        $fatal(1, "worker request comparison timed out");
    end
endmodule
