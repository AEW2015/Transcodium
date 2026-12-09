// Repack one reconstructed native macroblock into the I420 writer's 12 chunks.
module avc_uhd_i420_chunk_adapter #(
    parameter int FIRST_MB = 0,
    parameter int MACROBLOCKS = 3840
) (
    input logic clk, reset, start,
    input logic cancel, discard,
    input logic pixels_valid,
    output logic pixels_ready,
    input logic [15:0] pixels_address,
    input logic [1:0] pixels_plane,
    input logic [3:0] pixels_x, pixels_y,
    input logic pixels_size8,
    input logic [511:0] pixels,
    input logic pixels_last, pixels_error,
    output logic chunk_valid,
    input logic chunk_ready,
    output logic [3:0] chunk_index,
    output logic [511:0] chunk_pixels,
    output logic chunk_last, chunk_error,
    output logic input_complete, adapter_error
);
    typedef enum logic [1:0] {COLLECT, EMIT, ERROR_TOKEN, DROP} phase_t;
    phase_t phase;
    logic [511:0] y_data [4];
    logic [127:0] chroma_data [8];
    logic [23:0] covered, coverage, next_coverage;
    logic [15:0] next_mb, remaining;
    logic [3:0] emit_index;
    logic [1:0] y_chunk;
    logic [2:0] chroma_chunk;
    logic y_size8, bad_fragment, bad_coordinates, accepted, abort_pending;

    assign y_chunk = {pixels_y[3], pixels_x[3]};
    assign chroma_chunk = {pixels_plane[1], pixels_y[2], pixels_x[2]};
    always_comb begin
        bad_coordinates = pixels_x[1:0] != 0 || pixels_y[1:0] != 0;
        if (pixels_plane == 0) begin
            if (pixels_size8) begin
                bad_coordinates |= pixels_x[2] || pixels_y[2];
                coverage = 24'h000033 << {pixels_y[3], 1'b0, pixels_x[3], 1'b0};
            end else coverage = 24'h000001 << {pixels_y[3:2], pixels_x[3:2]};
        end else begin
            bad_coordinates |= pixels_plane == 3 || pixels_x[3] || pixels_y[3] || pixels_size8;
            coverage = 24'h010000 << chroma_chunk;
        end
    end
    assign next_coverage = covered | coverage;
    assign bad_fragment = pixels_error || bad_coordinates || pixels_address != next_mb ||
                          (coverage & covered) != 0 || pixels_last != (&next_coverage) || remaining == 0 ||
                          (pixels_plane == 0 && covered[15:0] != 0 && pixels_size8 != y_size8);
    assign pixels_ready = !reset && (phase == COLLECT || phase == DROP);
    assign accepted = pixels_valid && pixels_ready;
    assign input_complete = remaining == 0 ||
                            (phase == COLLECT && accepted && !bad_fragment && pixels_last && remaining == 1);
    assign chunk_valid = !reset && (phase == EMIT || phase == ERROR_TOKEN);
    assign chunk_index = emit_index;
    assign chunk_last = phase == EMIT && emit_index == 11;
    assign chunk_error = phase == ERROR_TOKEN;
    assign chunk_pixels = chunk_error ? '0 : emit_index < 4 ? y_data[emit_index[1:0]] :
                          {384'd0, chroma_data[3'(emit_index - 4'd4)]};

    always_ff @(posedge clk) begin
        if (reset || start) begin
            phase <= start && !reset ? COLLECT : DROP;
            next_mb <= 16'(FIRST_MB);
            remaining <= 16'(MACROBLOCKS);
            covered <= 0;
            emit_index <= 0;
            adapter_error <= 0;
            abort_pending <= 0;
        end else if (discard) begin
            // The writer has finished or abandoned the transaction.
            phase <= DROP;
            if (accepted && remaining == 0) adapter_error <= 1;
        end else case (phase)
            COLLECT: if (cancel || (accepted && bad_fragment)) begin
                adapter_error <= 1;
                phase <= ERROR_TOKEN;
            end else if (accepted) begin
                covered <= next_coverage;
                if (pixels_plane != 0) chroma_data[chroma_chunk] <= pixels[127:0];
                else begin
                    y_size8 <= pixels_size8;
                    if (pixels_size8) y_data[y_chunk] <= pixels;
                    else for (int row = 0; row < 4; ++row)
                        y_data[y_chunk][64*(4*int'(pixels_y[2])+row)+32*int'(pixels_x[2])+:32] <= pixels[32*row+:32];
                end
                if (pixels_last) begin
                    next_mb <= next_mb + 16'd1;
                    remaining <= remaining - 16'd1;
                    covered <= 0;
                    emit_index <= 0;
                    phase <= EMIT;
                end
            end
            EMIT: begin
                if (cancel) begin
                    adapter_error <= 1;
                    abort_pending <= 1;
                end
                if (chunk_ready) begin
                    if (abort_pending || cancel) phase <= ERROR_TOKEN;
                    else if (chunk_last) phase <= remaining == 0 ? DROP : COLLECT;
                    else emit_index <= emit_index + 4'd1;
                end
            end
            ERROR_TOKEN: if (chunk_ready) phase <= DROP;
            DROP: if (accepted && remaining == 0) adapter_error <= 1;
            default: phase <= DROP;
        endcase
    end
endmodule
