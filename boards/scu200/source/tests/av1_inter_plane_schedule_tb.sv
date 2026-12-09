`timescale 1ns/1ps

module av1_inter_plane_schedule_tb;
    logic clk = 0, reset = 1, start = 0, cancel_block = 0;
    always #2.5 clk = !clk;
    logic done, good, read_lane, write_lane, write_valid, level_lane, level_valid;
    logic write_ready, level_ready, luma_rows_loaded;
    logic [1:0] worker_start_ready, worker_start_valid;
    logic [1:0] worker_write_valid, worker_level_valid, worker_level_last;
    logic [1:0] worker_write_ready, worker_level_ready;
    logic [1:0] worker_result_valid, worker_result_good, worker_result_ready;
    logic [1:0] chroma_plane;
    av1_inter_plane_schedule dut (.*);

    typedef enum logic [2:0] {IDLE, FETCH, COMPUTE, DRAIN, RESULT} worker_state_t;
    worker_state_t state [2];
    logic [6:0] reads [2], compute [2], writes [2], levels [2];
    int cycles = 0;
    bit fail_cb = 0;
    logic [1:0] active_chroma;
    assign luma_rows_loaded = state[0] == FETCH && !read_lane && reads[0] == 1;
    assign write_ready = cycles%11 > 3;
    assign level_ready = cycles%5 != 2;

    for (genvar c=0; c<2; c++) begin : worker
        assign worker_start_ready[c] = state[c] == IDLE;
        assign worker_write_valid[c] = state[c] == DRAIN && writes[c] != 0;
        assign worker_level_valid[c] = state[c] == DRAIN && levels[c] != 0;
        assign worker_level_last[c] = levels[c] == 1;
        assign worker_result_valid[c] = state[c] == RESULT;
        assign worker_result_good[c] = c == 0 || !fail_cb || active_chroma != 1;
        always @(posedge clk) begin
            if (reset) state[c] <= IDLE;
            else case (state[c])
                IDLE: if (worker_start_valid[c]) begin
                    state[c] <= FETCH;
                    reads[c] <= c == 0 ? 16 : 8;
                    compute[c] <= c == 0 ? 24 : 4;
                    writes[c] <= c == 0 ? 64 : 16;
                    levels[c] <= c == 0 ? 16 : 8;
                    if (c == 1) active_chroma <= chroma_plane;
                end
                FETCH: if (read_lane == 1'(c)) begin
                    reads[c] <= reads[c]-1;
                    if (reads[c] == 1)
                        state[c] <= worker_result_good[c] ? COMPUTE : RESULT;
                end
                COMPUTE: begin
                    compute[c] <= compute[c]-1;
                    if (compute[c] == 1) state[c] <= DRAIN;
                end
                DRAIN: begin
                    if (worker_write_valid[c] && worker_write_ready[c]) writes[c] <= writes[c]-1;
                    if (worker_level_valid[c] && worker_level_ready[c]) levels[c] <= levels[c]-1;
                    if (writes[c] == 0 && levels[c] == 0) state[c] <= RESULT;
                end
                RESULT: if (worker_result_ready[c]) state[c] <= IDLE;
                default: state[c] <= IDLE;
            endcase
        end
    end

    int accepted_levels = 0, overlap_cycles = 0, chroma_stalls = 0, accepted_writes = 0;
    int cb_launches = 0, cr_launches = 0;
    logic write_held = 0, held_lane;
    always @(posedge clk) if (!reset) begin
        cycles <= cycles+1;
        if (start) begin
            accepted_levels <= 0;
            chroma_stalls <= 0;
            overlap_cycles <= 0;
            accepted_writes <= 0;
            cb_launches <= 0;
            cr_launches <= 0;
        end else begin
            if (worker_start_valid[1] && worker_start_ready[1]) begin
                if (!read_lane || state[0] == FETCH)
                    $fatal(1,"Chroma launched before final luma row");
                if (chroma_plane == 1) begin
                    if (state[0] == IDLE || state[0] == RESULT)
                        $fatal(1,"Cb did not overlap luma processing");
                    cb_launches <= cb_launches+1;
                end else if (chroma_plane == 2) cr_launches <= cr_launches+1;
                else $fatal(1,"Invalid chroma plane %0d",chroma_plane);
            end
            if (state[0] != IDLE && state[1] != IDLE) overlap_cycles <= overlap_cycles+1;
            if (worker_level_valid[1] && !worker_level_ready[1]) chroma_stalls <= chroma_stalls+1;
            if (level_valid && level_ready) begin
                if (accepted_levels >= 32 || level_lane != (accepted_levels >= 16) ||
                    (level_lane && chroma_plane != (accepted_levels < 24 ? 1 : 2)) ||
                    worker_level_last[level_lane] != (accepted_levels == 15 ||
                        accepted_levels == 23 || accepted_levels == 31))
                    $fatal(1,"Coefficient order failed at row %0d",accepted_levels);
                accepted_levels <= accepted_levels+1;
            end
            if (write_held && (!write_valid || held_lane != write_lane))
                $fatal(1,"Write owner changed while stalled");
            write_held <= write_valid && !write_ready;
            held_lane <= write_lane;
            if (write_valid && write_ready) begin
                if (worker_write_ready != (write_lane ? 2'b10 : 2'b01))
                    $fatal(1,"More than one worker retired a reconstructed word");
                accepted_writes <= accepted_writes+1;
            end
        end
    end

    initial begin
        int overlap, stalls;
        repeat (3) @(negedge clk);
        reset = 0;
        start = 1;
        @(negedge clk);
        start = 0;
        while (!done) @(negedge clk);
        if (!good || accepted_levels != 32 || accepted_writes != 96 || cb_launches != 1 ||
            cr_launches != 1 || overlap_cycles == 0 || chroma_stalls == 0)
            $fatal(1,"Incomplete inter block levels=%0d writes=%0d overlap=%0d stalls=%0d",
                   accepted_levels,accepted_writes,overlap_cycles,chroma_stalls);
        overlap = overlap_cycles;
        stalls = chroma_stalls;
        @(negedge clk);
        fail_cb = 1;
        start = 1;
        @(negedge clk);
        start = 0;
        while (!done) @(negedge clk);
        if (good || cb_launches != 1 || cr_launches != 0 || accepted_levels != 0 ||
            accepted_writes != 64 || state[0] != IDLE || state[1] != IDLE)
            $fatal(1,"Incomplete drain after chroma fetch error");
        $display("AV1_INTER_PLANE_SCHEDULE_PASS overlap_cycles=%0d ordered_rows=32 writes=96 chroma_hold=%0d failed_cb_drained=1",
                 overlap,stalls);
        $finish;
    end

    initial begin
        #10000;
        $fatal(1,"Inter-plane schedule watchdog");
    end
endmodule
