module au0_cycle_profile (
    input logic clk, reset, begin_slice, end_slice,
    input logic [15:0] first_mb,
    input logic [3:0] entropy_phase,
    input logic [2:0] arithmetic_phase,
    input logic [1:0] residual_bridge_phase, reconstruction_phase,
    input logic cmd_valid, cmd_ready,
    input logic [1:0] cmd_mode,
    input logic bit_valid, bit_ready,
    input logic header_valid, header_ready,
    input logic block_valid, block_ready, accept_coefficients,
    input logic pixels_valid, pixels_ready
);
    logic active;
    logic [15:0] start_address;
    localparam logic [3:0] RESIDUAL = 6;
    localparam logic [1:0] BYPASS = 1;
    int trace;
    int unsigned entropy_cycles [12];
    int unsigned arithmetic_cycles [5];
    int unsigned bridge_cycles [4];
    int unsigned recon_cycles [4];
    int unsigned commands [4];
    int unsigned residual_commands [4];
    int unsigned ready_bypass, bit_wait, header_wait, coefficient_wait, input_pause, pixel_pause;

    initial begin
        trace = $fopen("au0-cycle-profile.log", "w");
        if (trace == 0) $fatal(1, "failed to open AU0 cycle profile");
    end

    always @(posedge clk) begin
        if (reset || begin_slice) begin
            active <= begin_slice && !reset;
            start_address <= first_mb;
            entropy_cycles <= '{default: 0};
            arithmetic_cycles <= '{default: 0};
            bridge_cycles <= '{default: 0};
            recon_cycles <= '{default: 0};
            commands <= '{default: 0};
            residual_commands <= '{default: 0};
            ready_bypass <= 0;
            bit_wait <= 0;
            header_wait <= 0;
            coefficient_wait <= 0;
            input_pause <= 0;
            pixel_pause <= 0;
        end else if (active && end_slice) begin
            active <= 0;
            $fwrite(trace, "%0d", start_address);
            for (int i = 0; i < 12; ++i) $fwrite(trace, " %0d", entropy_cycles[i]);
            for (int i = 0; i < 5; ++i) $fwrite(trace, " %0d", arithmetic_cycles[i]);
            for (int i = 0; i < 4; ++i) $fwrite(trace, " %0d", bridge_cycles[i]);
            for (int i = 0; i < 4; ++i) $fwrite(trace, " %0d", recon_cycles[i]);
            for (int i = 0; i < 4; ++i) $fwrite(trace, " %0d", commands[i]);
            for (int i = 0; i < 4; ++i) $fwrite(trace, " %0d", residual_commands[i]);
            $fwrite(trace, " %0d %0d %0d %0d %0d %0d\n", ready_bypass, bit_wait, header_wait,
                    coefficient_wait, input_pause, pixel_pause);
        end else if (active) begin
            entropy_cycles[entropy_phase] <= entropy_cycles[entropy_phase] + 1;
            arithmetic_cycles[arithmetic_phase] <= arithmetic_cycles[arithmetic_phase] + 1;
            recon_cycles[reconstruction_phase] <= recon_cycles[reconstruction_phase] + 1;
            if (cmd_valid && cmd_ready) begin
                commands[cmd_mode] <= commands[cmd_mode] + 1;
                if (entropy_phase == RESIDUAL) residual_commands[cmd_mode] <= residual_commands[cmd_mode] + 1;
                if (cmd_mode == BYPASS && bit_valid) ready_bypass <= ready_bypass + 1;
            end
            if (entropy_phase == RESIDUAL) bridge_cycles[residual_bridge_phase] <= bridge_cycles[residual_bridge_phase] + 1;
            if (bit_ready && !bit_valid) bit_wait <= bit_wait + 1;
            if (header_valid && !header_ready) header_wait <= header_wait + 1;
            if (block_valid && !block_ready) coefficient_wait <= coefficient_wait + 1;
            if (block_valid && block_ready && !accept_coefficients) input_pause <= input_pause + 1;
            if (pixels_valid && !pixels_ready) pixel_pause <= pixel_pause + 1;
        end
    end
endmodule

bind sony_native_row_pixels_tb au0_cycle_profile profile (
    .clk, .reset(rst), .begin_slice(event_valid && event_ready), .end_slice(done_valid && done_ready), .first_mb,
    .entropy_phase(entropy.phase), .arithmetic_phase(entropy.decoder.phase),
    .residual_bridge_phase(entropy.bridge.phase), .reconstruction_phase(reconstruction.phase),
    .cmd_valid(entropy.cmd_valid), .cmd_ready(entropy.cmd_ready), .cmd_mode(entropy.cmd_mode),
    .bit_valid(entropy.bit_valid), .bit_ready(entropy.bit_ready),
    .header_valid, .header_ready, .block_valid, .block_ready, .accept_coefficients, .pixels_valid, .pixels_ready
);
