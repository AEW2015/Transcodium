// Independent byte comparison at the real writer boundary in the board model.
module p1_eight_tap_surface_probe (
    input logic clk, rst, launch,
    input logic awvalid, awready, wvalid, wready,
    input logic [32:0] surface_base, awaddr,
    input logic [255:0] wdata,
    input logic [31:0] wstrb,
    input logic done_valid, done_ready, surface_valid
);
    localparam int FRAME_BYTES = 1920 * 1080 * 3 / 2;
    localparam int LINES = FRAME_BYTES / 32;
    logic [7:0] expected [FRAME_BYTES];
    bit [LINES-1:0] issued;
    logic [32:0] base, accepted_address;
    logic [255:0] accepted_data;
    bit have_address, have_data, active;
    int checked_lines;

    initial begin
        string path;
        int fd, loaded;
        if (!$value$plusargs("scaler-nv12=%s", path)) $fatal(1, "pass the independent Q8 NV12 frame");
        fd = $fopen(path, "rb");
        if (fd == 0) $fatal(1, "could not open the independent Q8 NV12 frame");
        loaded = $fread(expected, fd);
        if (loaded != FRAME_BYTES || $fgetc(fd) != -1) $fatal(1, "independent Q8 NV12 size differs");
        $fclose(fd);
    end

    always @(posedge clk) begin
        int first_byte;
        if (rst) begin
            have_address = 0;
            have_data = 0;
            active = 0;
            checked_lines = 0;
        end else begin
            if (launch) begin
                if (active || have_address || have_data) $fatal(1, "new scaler surface overlapped an unfinished write");
                active = 1;
                base = surface_base;
                checked_lines = 0;
                issued = '0;
            end
            if (awvalid && awready) begin
                if (!active || have_address || awaddr < base || awaddr[4:0] != 0 || awaddr - base >= 33'(FRAME_BYTES))
                    $fatal(1, "Q8 surface address outside active aligned frame");
                accepted_address = awaddr;
                have_address = 1;
            end
            if (wvalid && wready) begin
                if (!active || have_data || wstrb != 32'hffffffff) $fatal(1, "Q8 surface W beat differs");
                have_data = 1;
                accepted_data = wdata;
            end
            if (have_address && have_data) begin
                first_byte = int'(accepted_address - base);
                if (issued[first_byte / 32]) $fatal(1, "Q8 surface line duplicated");
                for (int byte_index = 0; byte_index < 32; ++byte_index)
                    if (accepted_data[8*byte_index +: 8] !== expected[first_byte + byte_index])
                        $fatal(1, "Q8 surface mismatch at byte %0d", first_byte + byte_index);
                issued[first_byte / 32] = 1;
                checked_lines++;
                have_address = 0;
                have_data = 0;
            end
            if (done_valid && done_ready && surface_valid) begin
                if (!active || have_address || have_data || checked_lines != LINES || !(&issued))
                    $fatal(1, "published incomplete Q8 frame");
                active = 0;
                $display("PRORES_EIGHT_TAP_SURFACE_EXACT bytes=%0d lines=%0d ns=%0t", FRAME_BYTES, checked_lines, $time);
            end
        end
    end
endmodule

bind prores_half_nv12_bank2b p1_eight_tap_surface_probe eight_tap_surface_probe (
    .clk, .rst, .launch, .awvalid, .awready, .wvalid, .wready, .surface_base, .awaddr, .wdata, .wstrb,
    .done_valid, .done_ready, .surface_valid
);
