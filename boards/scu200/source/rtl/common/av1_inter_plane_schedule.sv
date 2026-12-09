`timescale 1ns/1ps

// Schedule one inter block on the existing Y and shared Cb/Cr workers.
// The packed-row port stays on Y through its final input row. Reconstructed
// words may interleave, while coefficient rows retain exact Y, Cb, Cr order.
module av1_inter_plane_schedule (
    input logic clk, reset, start, cancel_block,
    output logic done, good,
    output logic read_lane, write_lane, write_valid, level_lane, level_valid,
    input logic write_ready, level_ready,
    input logic [1:0] worker_start_ready,
    output logic [1:0] worker_start_valid,
    input logic luma_rows_loaded,
    input logic [1:0] worker_write_valid, worker_level_valid, worker_level_last,
    output logic [1:0] worker_write_ready, worker_level_ready,
    input logic [1:0] worker_result_valid, worker_result_good,
    output logic [1:0] worker_result_ready,
    output logic [1:0] chroma_plane
);
    logic running, failed, luma_started, luma_loaded, luma_done, cr_done;
    logic [1:0] active, level_plane;
    logic write_held, held_lane;
    wire [1:0] retire = worker_result_valid & worker_result_ready;
    wire cancel = failed || cancel_block || (|(retire & ~worker_result_good));
    wire level_is_chroma = level_plane != 0;
    wire [1:0] owned_write_valid = worker_write_valid & active;
    wire level_matches = level_plane == 0 || (level_plane == chroma_plane && level_plane != 3);

    assign worker_start_valid[0] = running && !cancel && !luma_started;
    assign worker_start_valid[1] = running && !cancel && luma_loaded && !active[1] && !cr_done;
    assign worker_result_ready = running ? active : 2'b00;
    assign done = running && (cancel ? active == 0 : luma_done && cr_done);
    assign good = !cancel;
    assign read_lane = luma_loaded;
    assign level_lane = level_is_chroma;
    assign level_valid = running && !cancel && level_matches && active[level_lane] &&
                         worker_level_valid[level_lane];
    assign worker_level_ready[0] = running && active[0] && (cancel || (level_plane == 0 && level_ready));
    assign worker_level_ready[1] = running && active[1] && (cancel || (level_is_chroma && level_matches && level_ready));
    assign write_lane = write_held ? held_lane : owned_write_valid[1];
    assign write_valid = running && owned_write_valid[write_lane];
    assign worker_write_ready[0] = write_valid && !write_lane && write_ready;
    assign worker_write_ready[1] = write_valid && write_lane && write_ready;

    always_ff @(posedge clk) begin
        if (reset || done) running <= 0;
        else if (start) running <= 1;

        if (reset || start) begin
            active <= 0;
            failed <= 0;
            luma_started <= 0;
            luma_loaded <= 0;
            luma_done <= 0;
            cr_done <= 0;
            chroma_plane <= 1;
            level_plane <= 0;
            write_held <= 0;
        end else if (running) begin
            if (cancel) failed <= 1;
            if (luma_rows_loaded) luma_loaded <= 1;
            if (worker_start_valid[0] && worker_start_ready[0]) begin
                active[0] <= 1;
                luma_started <= 1;
            end else if (retire[0]) begin
                active[0] <= 0;
                luma_done <= 1;
            end
            if (worker_start_valid[1] && worker_start_ready[1]) active[1] <= 1;
            else if (retire[1]) begin
                active[1] <= 0;
                if (chroma_plane == 1) chroma_plane <= 2;
                else cr_done <= 1;
            end
            if (level_valid && level_ready && worker_level_last[level_lane])
                level_plane <= level_plane + 1'b1;
            if (write_valid) begin
                held_lane <= write_lane;
                write_held <= !write_ready;
            end
        end
    end
endmodule
