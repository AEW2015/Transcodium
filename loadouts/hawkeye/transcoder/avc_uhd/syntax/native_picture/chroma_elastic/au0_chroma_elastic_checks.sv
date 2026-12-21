module au0_chroma_elastic_checks (
    input logic clk, rst, begin_slice, end_slice, header_take,
    input logic in_valid, in_ready, out_valid, out_ready, recon_ready, schedule_ready,
    input logic input_block_held, block_fault,
    input logic [1:0] occupancy,
    input logic [279:0] in_data, out_data
);
    int stream;
    int unsigned pushed, popped, bypasses, full_refills, early, full_held;
    int unsigned occupancy_cycles [3];
    logic [279:0] expected [2];
    logic head, tail;
    wire enqueue = in_valid && in_ready;
    wire dequeue = out_valid && out_ready;
    wire buffered = occupancy != 0;

    initial begin
        stream = $fopen("chroma-elastic.log", "w");
        if (stream == 0) $fatal(1, "could not open chroma elastic log");
    end

    always @(posedge clk) begin
        if (rst || begin_slice) begin
            pushed <= 0;
            popped <= 0;
            bypasses <= 0;
            full_refills <= 0;
            early <= 0;
            full_held <= 0;
            occupancy_cycles <= '{default: 0};
            head <= 0;
            tail <= 0;
        end else if (end_slice) begin
            if (buffered || pushed != popped) $fatal(1, "picture published with incomplete chroma queue retirement");
            $fdisplay(stream, "%0d %0d %0d %0d %0d %0d %0d %0d %0d", pushed, popped, bypasses,
                      full_refills, early, full_held, occupancy_cycles[0], occupancy_cycles[1], occupancy_cycles[2]);
        end else begin
            if (header_take && buffered) $fatal(1, "queued chroma advanced to a different macroblock header");
            if (pushed - popped != 32'(occupancy) || occupancy > 2) $fatal(1, "chroma queue lost its retirement credit");
            if (enqueue && block_fault && (buffered || !dequeue))
                $fatal(1, "failed chroma tail did not preserve direct in-order retirement");
            occupancy_cycles[occupancy] <= occupancy_cycles[occupancy] + 1;
            if (input_block_held && schedule_ready && occupancy == 2 && !in_ready) full_held <= full_held + 1;
            if (enqueue) begin
                pushed <= pushed + 1;
                if (!recon_ready) early <= early + 1;
                if (buffered || !dequeue) begin
                    expected[tail] <= in_data;
                    tail <= !tail;
                end
            end
            if (dequeue) begin
                popped <= popped + 1;
                if (out_data != (buffered ? expected[head] : in_data)) $fatal(1, "queued chroma bundle changed or reordered");
                if (buffered) head <= !head;
                else bypasses <= bypasses + 1;
            end
            if (enqueue && dequeue && occupancy == 2) full_refills <= full_refills + 1;
        end
    end
endmodule

/* verilator lint_off DECLFILENAME */
module au0_chroma_elastic_directed (input logic clk, rst);
    logic [3:0] cycle;
    logic in_valid, in_ready, out_valid, out_ready;
    logic [15:0] in_data, out_data;
    logic [1:0] occupancy;
    wire flush = rst || cycle == 11;
    assign in_valid = cycle == 0 || (cycle >= 2 && cycle <= 5) || (cycle >= 10 && cycle <= 12);
    assign out_ready = cycle == 0 || cycle == 5 || cycle == 7 || cycle == 8 || cycle == 11 || cycle == 13;

    always_comb begin
        case (cycle)
            0: in_data = 16'h0010;
            2: in_data = 16'h0020;
            3: in_data = 16'h0030;
            4, 5: in_data = 16'h0040;
            10: in_data = 16'hc7e1;
            11: in_data = 16'hffff;
            12: in_data = 16'hc7f1;
            default: in_data = 16'h0000;
        endcase
    end

    avc_uhd_chroma_block_queue #(.WIDTH(16)) unit (
        .clk, .flush, .in_valid, .in_ready, .in_data, .out_valid, .out_ready, .out_data, .occupancy
    );

    task automatic check(input logic [1:0] count, input logic push_ready, pop_valid, input logic [15:0] data);
        if (occupancy != count || in_ready != push_ready || out_valid != pop_valid || (pop_valid && data != out_data))
            $fatal(1, "directed chroma elastic queue failed at step %0d", cycle);
    endtask

    always @(posedge clk) begin
        if (rst) cycle <= 0;
        else if (cycle < 15) begin
            cycle <= cycle + 1'b1;
            case (cycle)
                0: check(0, 1, 1, 16'h0010);
                1, 9, 14: check(0, 1, 0, 0);
                2: check(0, 1, 1, 16'h0020);
                3: check(1, 1, 1, 16'h0020);
                4: check(2, 0, 1, 16'h0020);
                5: check(2, 1, 1, 16'h0020);
                6: check(2, 0, 1, 16'h0030);
                7: check(2, 1, 1, 16'h0030);
                8: check(1, 1, 1, 16'h0040);
                10: check(0, 1, 1, 16'hc7e1);
                11: check(1, 0, 0, 0);
                12: check(0, 1, 1, 16'hc7f1);
                13: check(1, 1, 1, 16'hc7f1);
                default: ;
            endcase
            if (cycle == 14) $display("CHROMA_ELASTIC_DIRECTED_PASS empty_bypass=1 held_head=1 full_block=1 full_refill=1 flush_wins=1 error_payload=1 fresh_after_flush=1");
        end
    end
endmodule
/* verilator lint_on DECLFILENAME */

bind sony_native_row_pixels_tb au0_chroma_elastic_directed queue_directed (.clk, .rst);
bind sony_native_row_pixels_tb au0_chroma_elastic_checks queue_checks (
    .clk, .rst(rst || (entropy_done && entropy_error)), .begin_slice(event_valid && event_ready), .end_slice(done_valid && done_ready),
    .header_take(header_valid && header_ready), .in_valid(chroma_in_valid), .in_ready(chroma_in_ready),
    .out_valid(chroma_out_valid), .out_ready(chroma_out_ready), .recon_ready(block_ready), .schedule_ready(accept_coefficients),
    .input_block_held(block_valid && input_chroma), .block_fault(block_error), .occupancy(chroma_occupancy),
    .in_data({owner_address, owner_i8, block_index, block_last, block_error, block_levels[255:0]}),
    .out_data({queued_address, queued_i8, queued_index, queued_last, queued_error, queued_levels})
);
