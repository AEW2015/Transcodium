module cache_control_tb;
    logic clk = 0, reset = 0;
    logic start_valid = 0, start_ready;
    logic [15:0] start_handle;
    logic start_cache_luma, start_cache_chroma;
    logic request_valid = 0, request_ready;
    logic [15:0] request_handle;
    logic [1:0] request_plane;
    logic [11:0] request_x, request_y;
    logic response_valid, response_ready = 0;
    logic [7:0] response_pixel;
    logic response_error, hit_commit;
    logic fetch_valid, fetch_ready = 0;
    logic [15:0] fetch_handle;
    logic [1:0] fetch_plane;
    logic [11:0] fetch_x, fetch_y;
    logic fetch_response_valid = 0, fetch_response_ready;
    logic [7:0] fetch_response_pixel;
    logic fetch_response_error;

    avc_uhd_inter_reference_cache dut (.*);

    task automatic step;
        #1 clk = 1;
        #1 clk = 0;
        #1;
    endtask

    task automatic begin_macroblock(input logic [15:0] handle, input logic luma, chroma);
        start_valid = 1;
        start_handle = handle;
        start_cache_luma = luma;
        start_cache_chroma = chroma;
        #1;
        if (!start_ready) $fatal(1, "previous macroblock did not drain");
        step();
        start_valid = 0;
    endtask

    task automatic read_sample(input logic [15:0] handle, input logic [1:0] plane,
                               input logic [11:0] x, y, input logic [7:0] value,
                               input logic expected_hit, source_error);
        logic have_response, request_taken, external_taken, done;
        int external_requests;
        have_response = 0;
        done = 0;
        external_requests = 0;
        request_valid = 1;
        {request_handle, request_plane, request_x, request_y} = {handle, plane, x, y};
        fetch_response_pixel = expected_hit ? ~value : value;
        fetch_response_error = source_error;
        for (int cycle = 0; cycle < 16 && !done; cycle++) begin
            fetch_ready = cycle >= 3;
            response_ready = cycle >= 7;
            fetch_response_valid = have_response;
            #1;
            request_taken = request_valid && request_ready;
            external_taken = fetch_valid && fetch_ready;
            if (fetch_valid && {fetch_handle, fetch_plane, fetch_x, fetch_y} != {handle, plane, x, y})
                $fatal(1, "fetch address changed during a stall or after tag collision");
            if (fetch_valid && expected_hit) $fatal(1, "unexpected physical read on a hit");
            if (external_taken) external_requests++;
            if (response_valid) begin
                if (response_pixel != value || response_error != source_error)
                    $fatal(1, "cache returned stale or incorrect sample");
                if (hit_commit != (expected_hit && response_ready)) $fatal(1, "cache hit retired incorrectly");
            end
            if (!response_ready && fetch_response_ready) $fatal(1, "external response retired while predictor stalled");
            if ((request_valid == 0) && !done && start_ready) $fatal(1, "new macroblock could overwrite a pending request");
            done = response_valid && response_ready;
            step();
            if (request_taken) request_valid = 0;
            if (external_taken) have_response = 1;
        end
        if (!done || external_requests != (expected_hit ? 0 : 1)) $fatal(1, "request count or completion differs");
        fetch_response_valid = 0;
        response_ready = 0;
        fetch_ready = 0;
    endtask

    initial begin
        reset = 1;
        step();
        reset = 0;
        begin_macroblock(16'h100, 1, 1);
        read_sample(16'h100, 0, 1, 2, 17, 0, 0);
        read_sample(16'h100, 0, 1, 2, 17, 1, 0);
        read_sample(16'h100, 0, 33, 34, 23, 0, 0);
        read_sample(16'h100, 0, 1, 2, 43, 0, 0);
        read_sample(16'h100, 0, 1, 2, 43, 1, 0);
        read_sample(16'h100, 1, 1, 2, 97, 0, 0);
        read_sample(16'h100, 2, 1, 2, 53, 0, 0);
        read_sample(16'h100, 1, 1, 2, 97, 1, 0);
        read_sample(16'h100, 2, 1, 2, 53, 1, 0);
        read_sample(16'h101, 0, 1, 2, 19, 0, 0);
        read_sample(16'h101, 0, 1, 2, 31, 0, 0);
        read_sample(16'h100, 0, 1, 2, 43, 1, 0);
        begin_macroblock(16'h100, 1, 0);
        read_sample(16'h100, 0, 1, 2, 91, 0, 1);
        read_sample(16'h100, 0, 1, 2, 67, 0, 0);
        read_sample(16'h100, 0, 1, 2, 67, 1, 0);
        read_sample(16'h100, 1, 1, 2, 81, 0, 0);
        read_sample(16'h100, 1, 1, 2, 87, 0, 0);
        $display("17 cache control transactions passed");
        $finish;
    end
endmodule
