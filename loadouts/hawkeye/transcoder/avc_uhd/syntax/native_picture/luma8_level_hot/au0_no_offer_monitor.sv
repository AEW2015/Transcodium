// Mutually exclusive attribution of the existing residual worker-no-offer counter.
module au0_no_offer_monitor (
    input logic clk, rst, begin_slice, end_slice, no_offer,
    input logic transform_8x8, block_valid, recon_ready, schedule_ready,
    input logic [2:0] i16_phase, i16_dc_state, i16_ac_state, i16_chroma_state, i8_luma_state, i8_chroma_state,
    input logic [1:0] i8_phase,
    input logic i16_dc_result, i16_ac_result, i16_chroma_result, i8_luma_result, i8_chroma_result
);
    logic [2:0] owner, worker_state;
    logic coefficient_result;
    int stream;
    int unsigned state_cycles [6][8], result_cycles [6], level_start_cycles [6];
    int unsigned block_transfer [6], recon_blocked [6], schedule_blocked [6], jointly_blocked [6];

    always_comb begin
        owner = 5;
        worker_state = 0;
        coefficient_result = 0;
        if (!transform_8x8) begin
            case (i16_phase)
                0: begin owner = 0; worker_state = i16_dc_state; coefficient_result = i16_dc_result; end
                1: begin owner = 1; worker_state = i16_ac_state; coefficient_result = i16_ac_result; end
                2: begin owner = 2; worker_state = i16_chroma_state; coefficient_result = i16_chroma_result; end
                default: ;
            endcase
        end else if (i8_phase == 1) begin
            owner = 3;
            worker_state = i8_luma_state;
            coefficient_result = i8_luma_result;
        end else if (i8_phase == 2) begin
            owner = 4;
            worker_state = i8_chroma_state;
            coefficient_result = i8_chroma_result;
        end
    end

    initial begin
        stream = $fopen("no-offer-attribution.log", "w");
        if (stream == 0) $fatal(1, "could not open worker no-offer attribution log");
    end

    always @(posedge clk) begin
        if (rst || begin_slice) begin
            state_cycles <= '{default: '{default: 0}};
            result_cycles <= '{default: 0};
            level_start_cycles <= '{default: 0};
            block_transfer <= '{default: 0};
            recon_blocked <= '{default: 0};
            schedule_blocked <= '{default: 0};
            jointly_blocked <= '{default: 0};
        end else if (end_slice) begin
            for (int index = 0; index < 6; ++index)
                $fdisplay(stream, "%0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d", index,
                          block_transfer[index], recon_blocked[index], schedule_blocked[index], jointly_blocked[index],
                          result_cycles[index], level_start_cycles[index], state_cycles[index][0], state_cycles[index][1],
                          state_cycles[index][2], state_cycles[index][3], state_cycles[index][4], state_cycles[index][5],
                          state_cycles[index][6], state_cycles[index][7]);
        end else if (no_offer) begin
            if (block_valid) begin
                case ({recon_ready, schedule_ready})
                    2'b11: block_transfer[owner] <= block_transfer[owner] + 1;
                    2'b01: recon_blocked[owner] <= recon_blocked[owner] + 1;
                    2'b10: schedule_blocked[owner] <= schedule_blocked[owner] + 1;
                    default: jointly_blocked[owner] <= jointly_blocked[owner] + 1;
                endcase
            end else begin
                state_cycles[owner][worker_state] <= state_cycles[owner][worker_state] + 1;
                if (coefficient_result) result_cycles[owner] <= result_cycles[owner] + 1;
                if ((owner == 0 && worker_state == 2) || (owner == 1 && worker_state == 3) ||
                    (owner >= 2 && owner <= 4 && worker_state == 4))
                    level_start_cycles[owner] <= level_start_cycles[owner] + 1;
            end
        end
    end
endmodule

bind sony_native_row_pixels_tb au0_no_offer_monitor no_offer_monitor_inst (
    .clk, .rst, .begin_slice(event_valid && event_ready), .end_slice(done_valid && done_ready),
    .no_offer(entropy.phase == 4'd6 && entropy.bridge.phase == 2'd0 && !entropy.request_valid),
    .transform_8x8(entropy.transform_8x8), .block_valid, .recon_ready(block_ready), .schedule_ready(accept_coefficients),
    .i16_phase(entropy.intra16.phase), .i8_phase(entropy.intra8.phase),
    .i16_dc_state(entropy.intra16.dc.phase), .i16_ac_state(entropy.intra16.ac.state),
    .i16_chroma_state(entropy.intra16.chroma.state), .i8_luma_state(entropy.intra8.luma.state),
    .i8_chroma_state(entropy.intra8.chroma.state), .i16_dc_result(entropy.intra16.dc.level_valid),
    .i16_ac_result(entropy.intra16.ac.level_valid), .i16_chroma_result(entropy.intra16.chroma.level_valid),
    .i8_luma_result(entropy.intra8.luma.level_valid), .i8_chroma_result(entropy.intra8.chroma.level_valid)
);
