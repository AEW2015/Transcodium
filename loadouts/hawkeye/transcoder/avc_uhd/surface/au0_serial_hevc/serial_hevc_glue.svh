    localparam logic [32:0] HD_BASE = 33'h1fe000000;
    logic source_ready, encoder_ready, encoding;
    assign start_ready = source_ready && !encoding;
    assign hevc_start = scale_done_valid && !scale_done_error && encoder_ready && !encoding;

    always_ff @(posedge clk) begin
        if (rst) encoding <= 0;
        else if (hevc_start) encoding <= 1;
        else if (hevc_done_valid && hevc_done_ready) encoding <= 0;
    end

    sony_au0_serial_scale_tb source (
        .start_valid(start_valid && !encoding), .start_ready(source_ready),
        .scale_done_ready(hevc_start || scale_done_error), .*
    );

    sony_hd_nv12_hevc encoder (
        .clk, .reset(rst), .start_valid(hevc_start), .start_ready(encoder_ready), .nv12_base(HD_BASE),
        .arvalid(hevc_arvalid), .arready(hevc_arready), .araddr(hevc_araddr),
        .rvalid(hevc_rvalid), .rlast(hevc_rlast), .rready(hevc_rready), .rresp(hevc_rresp), .rdata(hevc_rdata),
        .sample_fire(hevc_sample_fire), .sample_last(hevc_sample_last), .sample_data(hevc_sample_data),
        .bytes_valid(hevc_bytes_valid), .bytes_last(hevc_bytes_last), .bytes_ready(hevc_bytes_ready),
        .bytes_data(hevc_bytes_data), .bytes_count(hevc_bytes_count),
        .done_valid(hevc_done_valid), .done_error(hevc_done_error), .done_ready(hevc_done_ready)
    );
endmodule
