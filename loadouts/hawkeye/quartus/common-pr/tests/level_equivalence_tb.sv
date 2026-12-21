`timescale 1ns/1ps
module level_equivalence_tb;
    logic clk = 0, rst = 1, start_valid = 0;
    logic [2:0] log2_blocks = 1;
    logic in_valid = 0, in_last = 0, coeff_ready = 0, done_ready = 0;
    logic [31:0] in_word = 0;
    logic [2:0] in_bytes = 0;
    wire [1:0] start_ready, in_ready, coeff_valid, done_valid;
    wire [10:0] coeff_index[2];
    wire signed [15:0] coeff_value[2];
    wire [2:0] done_status[2];
    string filename;
    int file_handle, vectors = 0, events = 0, ticks = 0;

    prores_coefficients_v16 reference (
        .clk,.rst,.start_valid,.start_ready(start_ready[0]),.log2_blocks,.in_valid,.in_ready(in_ready[0]),
        .in_word,.in_bytes,.in_last,.coeff_valid(coeff_valid[0]),.coeff_ready,.coeff_index(coeff_index[0]),
        .coeff_value(coeff_value[0]),.done_valid(done_valid[0]),.done_ready,.done_status(done_status[0])
    );
    prores_coefficients candidate (
        .clk,.rst,.start_valid,.start_ready(start_ready[1]),.log2_blocks,.in_valid,.in_ready(in_ready[1]),
        .in_word,.in_bytes,.in_last,.coeff_valid(coeff_valid[1]),.coeff_ready,.coeff_index(coeff_index[1]),
        .coeff_value(coeff_value[1]),.done_valid(done_valid[1]),.done_ready,.done_status(done_status[1])
    );

    always #4 clk = ~clk;
    initial begin #200000; $fatal(1, "LEVEL feedback bench timeout"); end

    task automatic check_ports;
        if (start_ready[0] !== start_ready[1] || in_ready[0] !== in_ready[1] ||
            coeff_valid[0] !== coeff_valid[1] || done_valid[0] !== done_valid[1])
            $fatal(1, "LEVEL candidate changed a handshake, vector=%0d cycle=%0d", vectors, ticks);
        if (coeff_valid[0] && (coeff_index[0] !== coeff_index[1] || coeff_value[0] !== coeff_value[1]))
            $fatal(1, "LEVEL candidate changed a coefficient, vector=%0d cycle=%0d", vectors, ticks);
        if (done_valid[0] && done_status[0] !== done_status[1])
            $fatal(1, "LEVEL candidate changed terminal status, vector=%0d cycle=%0d", vectors, ticks);
    endtask

    task automatic tick;
        check_ports();
        if (coeff_valid[0] && coeff_ready) events++;
        @(posedge clk);
        #1;
        ticks++;
        check_ports();
    endtask

    task automatic run_case(input int bytes, expected_status, input logic [127:0] data);
        int sent, available;
        bit accepted;
        if (!start_ready[0]) $fatal(1, "missing entropy admission");
        start_valid = 1;
        tick();
        start_valid = 0;
        sent = 0;
        while (!done_valid[0]) begin
            coeff_ready = (ticks % 7) < 3;
            if (!in_valid && sent < bytes && (ticks % 5) != 0) begin
                available = (bytes - sent > 4) ? 4 : bytes - sent;
                in_valid = 1;
                in_bytes = 3'(available);
                in_word = data[127-sent*8-:32];
                in_last = (sent + available) == bytes;
            end
            #1;
            accepted = in_valid && in_ready[0];
            tick();
            if (accepted) begin
                in_valid = 0;
                sent += int'(in_bytes);
            end
        end
        in_valid = 0;
        if (done_status[0] !== 3'(expected_status))
            $fatal(1, "unexpected reference outcome, vector=%0d got=%0d", vectors, done_status[0]);
        repeat (3) tick();
        done_ready = 1;
        tick();
        done_ready = 0;
        vectors++;
    endtask

    initial begin
        int bytes, status, scanned;
        logic [127:0] data;
        if (!$value$plusargs("vectors=%s", filename)) $fatal(1, "missing LEVEL vectors");
        file_handle = $fopen(filename, "r");
        if (file_handle == 0) $fatal(1, "opening LEVEL vectors failed");
        tick();
        rst = 0;
        tick();
        do begin
            scanned = $fscanf(file_handle, "%d %d %h\n", bytes, status, data);
            if (scanned == 3) run_case(bytes, status, data);
        end while (scanned == 3);
        $fclose(file_handle);
        if (vectors != 145) $fatal(1, "unexpected LEVEL vector count: %0d", vectors);
        $display("LEVEL_PREFIX_HANDSHAKE_PASS vectors=%0d coefficient_events=%0d checked_cycles=%0d", vectors, events, ticks);
        $finish;
    end
endmodule
