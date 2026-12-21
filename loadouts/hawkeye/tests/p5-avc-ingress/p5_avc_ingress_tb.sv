`timescale 1ns/1ps
module p5_avc_ingress_tb;
    localparam int WIDTH = 1920, HEIGHT = 1080;
    localparam int LUMA_BYTES = WIDTH * HEIGHT;
    localparam int VISIBLE_BYTES = LUMA_BYTES * 3 / 2;
    localparam int CODED_BYTES = (WIDTH / 16) * ((HEIGHT + 15) / 16) * 384;

    logic clk = 0, reset = 1;
    logic start_valid = 0, start_ready, byte_valid = 0, byte_ready, byte_last = 0;
    logic pixel_valid, pixel_ready = 0, done_valid, done_ready = 0;
    logic [7:0] byte_data = 0, pixel_data, done_status;
    byte unsigned stock [VISIBLE_BYTES];
    always #4 clk = !clk;

    avc_intra_pcm_decode1080 dut (
        .clk, .reset, .start_valid, .start_ready, .byte_valid, .byte_ready, .byte_data, .byte_last,
        .byte_pair_available(1'b0), .byte_data_next(8'b0), .byte_pair(),
        .pixel_valid, .pixel_ready, .pixel_data, .pixel_data_next(), .done_valid, .done_ready, .done_status
    );

    function automatic int visible_offset(input int position);
        int mb, sample_offset, plane, side, x, y, stride, height, offset;
        mb = position / 384;
        sample_offset = position % 384;
        plane = sample_offset < 256 ? 0 : sample_offset < 320 ? 1 : 2;
        side = plane == 0 ? 16 : 8;
        stride = plane == 0 ? WIDTH : WIDTH / 2;
        height = plane == 0 ? HEIGHT : HEIGHT / 2;
        offset = plane == 0 ? 0 : LUMA_BYTES + (plane - 1) * LUMA_BYTES / 4;
        if (plane != 0) sample_offset = (sample_offset - 256) % 64;
        x = (mb % (WIDTH / 16)) * side + sample_offset % side;
        y = (mb / (WIDTH / 16)) * side + sample_offset / side;
        return y < height ? offset + y * stride + x : -1;
    endfunction

    task automatic probe(input int index, input string input_file, input int input_bytes,
                         input logic [7:0] expected_status, input int first_error_bytes);
        int source, value, accepted, samples, compared, error_at, cycles, offset;
        source = $fopen(input_file, "rb");
        if (source == 0 || !start_ready) $fatal(1, "cannot start sample %0d", index);
        accepted = 0;
        samples = 0;
        compared = 0;
        error_at = 0;
        cycles = 0;
        start_valid = 1;
        @(negedge clk);
        start_valid = 0;
        while (!done_valid) begin
            cycles++;
            if (cycles > 6 * input_bytes) $fatal(1, "access unit did not drain");
            if (error_at == 0 && done_status != 0) error_at = accepted;
            if (!byte_valid && accepted < input_bytes && cycles % 7 != 2) begin
                value = $fgetc(source);
                if (value < 0) $fatal(1, "short access unit");
                byte_data = 8'(value);
                byte_last = accepted + 1 == input_bytes;
                byte_valid = 1;
            end
            pixel_ready = cycles % 5 != 4;
            @(posedge clk);
            if (expected_status != 0 && pixel_valid)
                $fatal(1, "unsupported picture emitted a provisional pixel");
            if (pixel_valid && pixel_ready) begin
                offset = visible_offset(samples);
                if (offset >= 0) begin
                    if (pixel_data !== stock[offset]) $fatal(1, "stock I420 mismatch at %0d", offset);
                    compared++;
                end
                samples++;
            end
            if (byte_valid && byte_ready) begin
                accepted++;
                @(negedge clk);
                byte_valid = 0;
                byte_last = 0;
            end else @(negedge clk);
        end
        if (accepted != input_bytes || $fgetc(source) != -1 || error_at != first_error_bytes)
            $fatal(1, "incorrect exact input drain or first-error boundary");
        if (expected_status == 0 && (samples != CODED_BYTES || compared != VISIBLE_BYTES))
            $fatal(1, "accepted control did not reproduce the stock visible extent");
        repeat (4) begin
            if (!done_valid || done_status != expected_status || start_ready || pixel_valid)
                $fatal(1, "status changed while the result was held");
            @(negedge clk);
        end
        $fclose(source);
        $display("P5_INGRESS_RESULT case=%0d status=%02h drain_bytes=%0d first_error_bytes=%0d samples=%0d stock_bytes=%0d",
                 index, done_status, accepted, error_at, samples, compared);
        done_ready = 1;
        @(negedge clk);
        done_ready = 0;
    endtask

    initial begin
        string sony, accepted_control, stock_path;
        int file, bytes;
        if (!$value$plusargs("sony=%s", sony) || !$value$plusargs("control=%s", accepted_control) ||
            !$value$plusargs("stock=%s", stock_path))
            $fatal(1, "pass the checked access-unit and stock I420 paths");
        file = $fopen(stock_path, "rb");
        if (file == 0) $fatal(1, "cannot open stock control");
        bytes = $fread(stock, file);
        if (bytes != VISIBLE_BYTES || $fgetc(file) != -1) $fatal(1, "unexpected stock reference extent");
        $fclose(file);
        repeat (4) @(negedge clk);
        reset = 0;
        @(negedge clk);
        probe(0, sony, 2227959, 8'h20, 11);
        probe(1, accepted_control, 3149816, 8'h00, 0);
        probe(2, sony, 2227959, 8'h20, 11);
        $display("P5_INGRESS_PASS");
        $finish;
    end
endmodule
