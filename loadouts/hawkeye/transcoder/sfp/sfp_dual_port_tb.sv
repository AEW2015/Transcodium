`timescale 1ns/1ps

module sfp_dual_port_tb;
    localparam int FRAME_BYTES = 1518;
    logic clk = 0;
    logic reset = 1;
    always #3.2 clk = ~clk;

    logic [63:0] rx_data [2];
    logic [7:0] rx_ctrl [2];
    logic ready [2];
    wire valid [2];
    wire signed [31:0] length [2];
    wire [FRAME_BYTES*8-1:0] frame [2];
    wire signed [31:0] high_water [2], fcs_errors [2], framing_errors [2], overflow [2];
    wire signed [31:0] starts_lane0 [2], starts_lane4 [2];

    int stimulus [2], expected [2];
    int expected_frames [2], expected_fcs [2], expected_overflow [2], minimum_peak [2];
    int expected_lane0 [2], expected_lane4 [2];
    int received [2];
    logic stalled [2];
    logic [FRAME_BYTES*8-1:0] stalled_frame [2];
    int stalled_length [2];
    int cycle = 0;
    int overlapping_cycles = 0;
    string case_directory;

    for (genvar port = 0; port < 2; ++port) begin : receiver
        sfp_xgmii_rx_model #(.FRAME_BYTES(FRAME_BYTES)) rx (
            .clk(clk), .reset(reset),
            .rx_data(rx_data[port]), .rx_ctrl(rx_ctrl[port]),
            .out_ready(ready[port]), .out_valid(valid[port]),
            .out_length(length[port]), .out_data(frame[port]),
            .high_water(high_water[port]), .fcs_errors(fcs_errors[port]),
            .framing_errors(framing_errors[port]), .overflow_drops(overflow[port]),
            .starts_lane0(starts_lane0[port]), .starts_lane4(starts_lane4[port])
        );
    end

    always @(posedge clk) begin : scoreboard
        int expected_length;
        logic [FRAME_BYTES*8-1:0] expected_data;

        if (reset) begin
            received[0] = 0;
            received[1] = 0;
            stalled[0] = 0;
            stalled[1] = 0;
        end else begin
            if (rx_ctrl[0] != 8'hff && rx_ctrl[1] != 8'hff)
                overlapping_cycles++;
            for (int port = 0; port < 2; ++port) begin
                if (stalled[port] && (!valid[port] || frame[port] !== stalled_frame[port] ||
                                     length[port] != stalled_length[port]))
                    $fatal(1, "Port %0d changed output under backpressure", port);
                if (valid[port] && ready[port]) begin
                    if (received[port] >= expected_frames[port] ||
                        $fscanf(expected[port], "%d %h", expected_length, expected_data) != 2)
                        $fatal(1, "Port %0d produced an unexpected frame", port);
                    if (length[port] != expected_length || frame[port] !== expected_data)
                        $fatal(1, "Port %0d frame %0d differs from expected length/payload/FCS at cycle %0d",
                               port, received[port], cycle);
                    received[port]++;
                end
                stalled[port] = valid[port] && !ready[port];
                if (stalled[port]) begin
                    stalled_frame[port] = frame[port];
                    stalled_length[port] = length[port];
                end
            end
        end
    end

    initial begin : play
        int status0, status1;
        int consumer_ready;
        logic [7:0] control;
        logic [63:0] data;

        if (!$value$plusargs("case=%s", case_directory))
            $fatal(1, "Supply +case=<fixture directory>");
        for (int port = 0; port < 2; ++port) begin
            stimulus[port] = $fopen($sformatf("%s/stimulus-%0d.txt", case_directory, port), "r");
            expected[port] = $fopen($sformatf("%s/expected-%0d.txt", case_directory, port), "r");
            if (!stimulus[port] || !expected[port])
                $fatal(1, "Could not open fixtures for port %0d", port);
            if ($fscanf(expected[port], "%d %d %d %d %d %d", expected_frames[port],
                        expected_fcs[port], expected_overflow[port], minimum_peak[port],
                        expected_lane0[port], expected_lane4[port]) != 6)
                $fatal(1, "Missing expected metadata for port %0d", port);
        end
        repeat (2) @(negedge clk);
        do begin
            status0 = $fscanf(stimulus[0], "%h %h %d", control, data, consumer_ready);
            rx_ctrl[0] = control;
            rx_data[0] = data;
            ready[0] = consumer_ready != 0;
            status1 = $fscanf(stimulus[1], "%h %h %d", control, data, consumer_ready);
            rx_ctrl[1] = control;
            rx_data[1] = data;
            ready[1] = consumer_ready != 0;
            if (status0 == 3 && status1 == 3) begin
                reset = 0;
                @(negedge clk);
                cycle++;
            end else if (status0 > 0 || status1 > 0 || !$feof(stimulus[0]) || !$feof(stimulus[1]))
                $fatal(1, "Incomplete paired stimulus at cycle %0d", cycle);
        end while (status0 == 3);
        for (int port = 0; port < 2; ++port) begin
            if (received[port] != expected_frames[port] || fcs_errors[port] != expected_fcs[port] ||
                framing_errors[port] != 0 || overflow[port] != expected_overflow[port] ||
                starts_lane0[port] != expected_lane0[port] || starts_lane4[port] != expected_lane4[port] ||
                high_water[port] < minimum_peak[port] || valid[port])
                $fatal(1, "Port %0d mismatch: delivered=%0d FCS=%0d framing=%0d overflow=%0d lane0=%0d lane4=%0d peak=%0d",
                       port, received[port], fcs_errors[port], framing_errors[port], overflow[port],
                       starts_lane0[port], starts_lane4[port], high_water[port]);
            if (starts_lane0[port] + starts_lane4[port] !=
                received[port] + fcs_errors[port] + overflow[port])
                $fatal(1, "Port %0d frame accounting mismatch", port);
            $display("Port %0d: delivered=%0d FCS=%0d framing=%0d overflow=%0d lane0=%0d lane4=%0d peak=%0d",
                     port, received[port], fcs_errors[port], framing_errors[port], overflow[port],
                     starts_lane0[port], starts_lane4[port], high_water[port]);
            $fclose(stimulus[port]);
            $fclose(expected[port]);
        end
        if (overlapping_cycles == 0)
            $fatal(1, "Sources never transmitted concurrently");
        $display("DUAL_PORT: PASS (cycles=%0d overlapping data cycles=%0d)", cycle, overlapping_cycles);
        $finish;
    end
endmodule
