// Control-clock ownership for the two-slot HawkEye mailbox layout.
// The PCIe side must synchronize complete grant and fenced-finish messages.
module hawkeye_dma_slot_reservation #(parameter bit SINGLE_SLOT = 1'b0) (
    input logic clk, reset_n, isolated, acquire_enable,
    input logic [1:0] active_banks,
    input logic [3:0] input_slot_free,
    input logic [1:0] lease_valid,
    input logic [1:0][31:0] lease_length,
    input logic [1:0][$bits(hawkeye_frame_pkg::frame_tag_t)-1:0] lease_tag,

    input logic h2c_reserve, h2c_bank, h2c_slot,
    input logic [31:0] h2c_length,
    output logic h2c_granted,
    input logic h2c_finish, h2c_finish_ok,
    output logic h2c_finished,
    output logic upload_publish,
    output logic [1:0] upload_publish_target,
    output logic [31:0] upload_publish_bytes,
    output logic [3:0] input_tainted,

    input logic c2h_reserve, c2h_bank,
    input hawkeye_frame_pkg::frame_tag_t c2h_tag,
    output logic c2h_granted, c2h_slot,
    output logic [31:0] c2h_length,
    input logic c2h_finish, c2h_finish_ok,
    output logic c2h_finished,

    input logic host_release, host_release_bank,
    input hawkeye_frame_pkg::frame_tag_t host_release_tag,
    output logic host_release_accepted,
    output logic [3:0] dma_slot_block,
    output logic dma_idle
);
    import hawkeye_frame_pkg::*;
    localparam logic [31:0] INPUT_BYTES = 32'h003f_ff80;
    localparam logic [31:0] OUTPUT_BYTES = 32'h0001_0000;

    logic h2c_held, c2h_held;
    logic [1:0] held_input, held_output;
    logic [31:0] held_input_bytes, held_output_bytes;
    frame_tag_t held_output_tag;
    logic [1:0] captured;
    logic [1:0][$bits(frame_tag_t)-1:0] captured_tag;
    logic [1:0][31:0] captured_length;
    wire [1:0] lease_parity;

    wire [1:0] upload_target = {h2c_bank, h2c_slot};
    wire [1:0] download_target = {c2h_bank, !SINGLE_SLOT && c2h_tag.sequence_id[0]};
    wire [1:0] release_target = {host_release_bank, !SINGLE_SLOT && host_release_tag.sequence_id[0]};
    wire leased_upload = lease_valid[h2c_bank] && lease_parity[h2c_bank] == h2c_slot;
    wire held_input_aliased = lease_valid[held_input[1]] && lease_parity[held_input[1]] == held_input[0];
    wire capture_complete = c2h_finished && c2h_finish_ok && !isolated && active_banks[held_output[1]] &&
                            lease_valid[held_output[1]] && lease_tag[held_output[1]] == held_output_tag &&
                            lease_length[held_output[1]] == held_output_bytes;

    assign dma_slot_block = (h2c_held ? 4'b0001 << held_input : 4'd0) |
                            (c2h_held ? 4'b0001 << held_output : 4'd0);
    assign dma_idle = !h2c_held && !c2h_held;
    assign h2c_granted = reset_n && acquire_enable && !isolated && h2c_reserve && !h2c_held &&
                         active_banks[h2c_bank] && (!SINGLE_SLOT || !h2c_slot) && input_slot_free[upload_target] && !leased_upload &&
                         !dma_slot_block[upload_target] && h2c_length != 0 && h2c_length <= INPUT_BYTES;
    assign h2c_finished = reset_n && h2c_finish && h2c_held && held_input == upload_target &&
                          held_input_bytes == h2c_length;
    assign upload_publish = h2c_finished && h2c_finish_ok && !isolated && active_banks[held_input[1]] &&
                            input_slot_free[held_input] && !held_input_aliased;
    assign upload_publish_target = held_input;
    assign upload_publish_bytes = held_input_bytes;

    assign c2h_slot = download_target[0];
    assign c2h_length = lease_length[c2h_bank];
    assign c2h_granted = reset_n && acquire_enable && !isolated && c2h_reserve && !c2h_held &&
                         active_banks[c2h_bank] && !dma_slot_block[download_target] && lease_valid[c2h_bank] &&
                         lease_tag[c2h_bank] == c2h_tag && c2h_length != 0 && c2h_length <= OUTPUT_BYTES &&
                         !(host_release_accepted && release_target == download_target);
    assign c2h_finished = reset_n && c2h_finish && c2h_held && held_output == download_target &&
                          held_output_tag == c2h_tag;
    assign host_release_accepted = reset_n && host_release && !isolated && active_banks[host_release_bank] &&
                                   captured[host_release_bank] && captured_tag[host_release_bank] == host_release_tag &&
                                   lease_valid[host_release_bank] && lease_tag[host_release_bank] == host_release_tag &&
                                   lease_length[host_release_bank] == captured_length[host_release_bank] &&
                                   !dma_slot_block[release_target];

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            h2c_held <= 0;
            c2h_held <= 0;
            held_input <= 0;
            held_output <= 0;
            held_input_bytes <= 0;
            held_output_bytes <= 0;
            held_output_tag <= '0;
            input_tainted <= 0;
        end else begin
            if (h2c_granted) begin
                h2c_held <= 1;
                held_input <= upload_target;
                held_input_bytes <= h2c_length;
                input_tainted[upload_target] <= 1;
            end
            if (h2c_finished) h2c_held <= 0;
            if (upload_publish) input_tainted[held_input] <= 0;
            if (c2h_granted) begin
                c2h_held <= 1;
                held_output <= download_target;
                held_output_bytes <= c2h_length;
                held_output_tag <= c2h_tag;
            end
            if (c2h_finished) c2h_held <= 0;
        end
    end

    for (genvar bank = 0; bank < 2; bank++) begin : captures
        assign lease_parity[bank] = !SINGLE_SLOT && lease_tag[bank][0];

        always_ff @(posedge clk or negedge reset_n) begin
            if (!reset_n) begin
                captured[bank] <= 0;
                captured_tag[bank] <= '0;
                captured_length[bank] <= 0;
            end else if (capture_complete && held_output[1] == 1'(bank)) begin
                captured[bank] <= 1;
                captured_tag[bank] <= held_output_tag;
                captured_length[bank] <= held_output_bytes;
            end else if (isolated || !active_banks[bank] || !lease_valid[bank] || lease_tag[bank] != captured_tag[bank] ||
                         lease_length[bank] != captured_length[bank] ||
                         (c2h_granted && c2h_bank == 1'(bank)) ||
                         (host_release_accepted && host_release_bank == 1'(bank))) begin
                captured[bank] <= 0;
            end
        end
    end
endmodule
