// Join four independently decoded slice sequences at the existing column
// boundary. Each worker parses the same packet but decodes only its slices.
module prores_frame_decode #(
    parameter bit OVERLAP = 1'b0,
    parameter bit PARALLEL_SLICES = OVERLAP
) (
    input logic clk, rst,
    input logic start_valid,
    output logic start_ready,
    input logic [23:0] frame_bytes,
    output logic mem_req_valid,
    input logic mem_req_ready,
    output logic [23:0] mem_req_offset,
    output logic [3:0] mem_req_bytes,
    output logic [1:0] mem_req_worker,
    input logic mem_rsp_valid,
    output logic mem_rsp_ready,
    input logic [63:0] mem_rsp_data,
    input logic mem_rsp_error,
    output logic pixel_valid,
    input logic pixel_ready,
    output logic [1:0] pixel_plane,
    output logic [11:0] pixel_x, pixel_y,
    output logic [79:0] pixels,
    output logic done_valid,
    input logic done_ready,
    output logic [4:0] done_status
);
    if (!PARALLEL_SLICES) begin : serial
        assign mem_req_worker = 0;
        prores_frame_decode_worker #(.OVERLAP(OVERLAP)) worker (.pixel_slice(), .pixel_slice_last(), .*);
    end else begin : parallel
        typedef enum logic [1:0] {IDLE, RUN, DRAIN, COMPLETE} state_t;
        state_t state;

        logic [3:0] worker_start_ready, worker_req, worker_req_ready, worker_rsp_ready;
        logic [3:0] worker_pixel_valid, worker_pixel_ready, worker_slice_last, worker_done;
        logic [1:0] worker_plane [4];
        logic [3:0] worker_req_bytes [4];
        logic [4:0] worker_status [4];
        logic [11:0] worker_x [4], worker_y [4];
        logic [15:0] worker_slice [4];
        logic [23:0] worker_req_offset [4];
        logic [79:0] worker_pixels [4];

        logic fault, out_of_order, worker_reset;
        logic [4:0] failed_status;
        logic [1:0] select_req, request_pick, response_pick, prefer_worker, held_pick, selected_pixel;
        logic request_held, pending, pixel_advance, output_valid;
        logic [23:0] held_offset;
        logic [3:0] held_bytes;
        logic [15:0] next_slice;

        assign start_ready = !rst && state == IDLE && (&worker_start_ready);
        assign done_valid = !rst && state == COMPLETE;
        assign worker_reset = rst || state == DRAIN || (state == COMPLETE && done_status != 0);
        assign request_pick = request_held ? held_pick : select_req;
        assign mem_req_worker = request_pick;
        assign mem_req_valid = !rst && !pending && (request_held || (state == RUN && |worker_req));
        assign mem_req_offset = request_held ? held_offset : worker_req_offset[request_pick];
        assign mem_req_bytes = request_held ? held_bytes : worker_req_bytes[request_pick];
        assign mem_rsp_ready = !rst && pending && (state == DRAIN || worker_rsp_ready[response_pick]);

        assign selected_pixel = next_slice[1:0];
        assign pixel_valid = !rst && output_valid;
        assign pixel_advance = !output_valid || pixel_ready;
        assign out_of_order = worker_pixel_valid[selected_pixel] && worker_slice[selected_pixel] != next_slice;
        assign fault = failed_status != 0;
        always_comb begin
            select_req = prefer_worker;
            failed_status = out_of_order ? 5'd31 : 0;
            for (int lane = 3; lane >= 0; lane--) begin
                if (worker_req[prefer_worker + 2'(lane)]) select_req = prefer_worker + 2'(lane);
                if (worker_done[lane] && worker_status[lane] != 0) failed_status = worker_status[lane];
            end
        end

        for (genvar lane = 0; lane < 4; lane++) begin : workers
            assign worker_req_ready[lane] = state == RUN && mem_req_valid && mem_req_ready && request_pick == 2'(lane);
            assign worker_pixel_ready[lane] = state == RUN && !fault && pixel_advance && selected_pixel == 2'(lane);
            prores_frame_decode_worker #(.OVERLAP(OVERLAP), .WORKER_INDEX(lane)) worker (
                .clk, .rst(worker_reset), .start_valid(start_valid && start_ready), .start_ready(worker_start_ready[lane]),
                .frame_bytes, .mem_req_valid(worker_req[lane]), .mem_req_ready(worker_req_ready[lane]),
                .mem_req_offset(worker_req_offset[lane]), .mem_req_bytes(worker_req_bytes[lane]),
                .mem_rsp_valid(state == RUN && pending && response_pick == 2'(lane) && mem_rsp_valid),
                .mem_rsp_ready(worker_rsp_ready[lane]), .mem_rsp_data, .mem_rsp_error,
                .pixel_valid(worker_pixel_valid[lane]), .pixel_ready(worker_pixel_ready[lane]),
                .pixel_plane(worker_plane[lane]), .pixel_x(worker_x[lane]), .pixel_y(worker_y[lane]),
                .pixels(worker_pixels[lane]), .pixel_slice(worker_slice[lane]), .pixel_slice_last(worker_slice_last[lane]),
                .done_valid(worker_done[lane]), .done_ready(done_valid && done_ready), .done_status(worker_status[lane])
            );
        end

        always_ff @(posedge clk) begin
            if (rst) begin
                state <= IDLE;
                pending <= 0;
                request_held <= 0;
                prefer_worker <= 0;
                output_valid <= 0;
                next_slice <= 0;
                done_status <= 0;
            end else begin
                if (mem_req_valid && mem_req_ready) begin
                    pending <= 1;
                    request_held <= 0;
                    response_pick <= request_pick;
                    prefer_worker <= request_pick + 1'b1;
                end else if (mem_req_valid && !request_held) begin
                    request_held <= 1;
                    held_pick <= request_pick;
                    held_offset <= mem_req_offset;
                    held_bytes <= mem_req_bytes;
                end
                if (mem_rsp_valid && mem_rsp_ready) pending <= 0;

                if (pixel_advance) begin
                    output_valid <= state == RUN && !fault && worker_pixel_valid[selected_pixel];
                    if (state == RUN && !fault && worker_pixel_valid[selected_pixel]) begin
                        pixel_plane <= worker_plane[selected_pixel];
                        pixel_x <= worker_x[selected_pixel];
                        pixel_y <= worker_y[selected_pixel];
                        pixels <= worker_pixels[selected_pixel];
                        if (worker_slice_last[selected_pixel]) next_slice <= next_slice + 1'b1;
                    end
                end
                case (state)
                    IDLE: if (start_valid && start_ready) begin
                        next_slice <= 0;
                        done_status <= 0;
                        state <= RUN;
                    end
                    RUN: if (fault) begin
                        done_status <= failed_status;
                        state <= DRAIN;
                    end else if ((&worker_done) && !output_valid) begin
                        state <= COMPLETE;
                    end
                    DRAIN: if (!pending && !request_held && !output_valid) state <= COMPLETE;
                    COMPLETE: if (done_ready) state <= IDLE;
                    default: state <= IDLE;
                endcase
            end
        end
    end
endmodule
