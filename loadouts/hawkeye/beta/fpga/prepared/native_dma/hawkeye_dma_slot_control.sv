// Cross the V6 BAR reservation and fenced-finish handshakes before
// applying the slot and tag checks in the static mailbox clock domain.
module hawkeye_dma_slot_control (
    input logic core_clk, control_clk, reset_n, legacy_idle,

    input logic h2c_reserve, h2c_bank, h2c_slot,
    input logic [31:0] h2c_length,
    input logic h2c_release, h2c_release_ok,
    output logic h2c_granted, h2c_released,

    input logic c2h_reserve, c2h_bank,
    input hawkeye_frame_pkg::frame_tag_t c2h_tag,
    input logic c2h_release, c2h_release_ok,
    output logic c2h_granted, c2h_released, c2h_slot,
    output logic [31:0] c2h_length, c2h_marker_length,
    output logic core_idle, core_fault,

    input logic acquire_enable, isolated,
    input logic [1:0] active_banks,
    input logic [31:0] control_persona_epoch,
    input logic [1:0][31:0] control_stream_epoch,
    input logic [3:0] input_slot_free,
    input logic [1:0] lease_valid,
    input logic [1:0][31:0] lease_length,
    input logic [1:0][$bits(hawkeye_frame_pkg::frame_tag_t)-1:0] lease_tag,
    input logic host_release, host_release_bank,
    input hawkeye_frame_pkg::frame_tag_t host_release_tag,
    output logic host_release_accepted,

    output logic upload_publish,
    output logic [1:0] upload_publish_target,
    output logic [31:0] upload_publish_bytes,
    output logic [3:0] input_tainted, dma_slot_block,
    output logic [1:0] capture_claim,
    output logic control_dma_idle
);
    import hawkeye_frame_pkg::*;
    localparam int H2C_IDENTITY_WIDTH = 34;
    localparam int C2H_IDENTITY_WIDTH = 1 + $bits(frame_tag_t);
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [1:0] core_reset = 0, control_reset = 0;
    wire core_run_n = core_reset[1];
    wire control_run_n = control_reset[1];
    logic h2c_core_idle, c2h_core_idle, h2c_fault, c2h_fault;
    logic h2c_control_idle, c2h_control_idle, reservation_idle;

    logic ctrl_h2c_reserve, ctrl_h2c_bank, ctrl_h2c_slot, ctrl_h2c_finish, ctrl_h2c_finish_ok;
    logic ctrl_h2c_granted, ctrl_h2c_finished;
    logic [31:0] ctrl_h2c_length;
    logic [31:0] upload_persona_epoch, upload_stream_epoch;

    logic ctrl_c2h_reserve, ctrl_c2h_bank, ctrl_c2h_finish, ctrl_c2h_finish_ok;
    logic ctrl_c2h_granted, ctrl_c2h_finished, ctrl_c2h_slot, unused_marker_slot;
    logic [31:0] ctrl_c2h_length;
    frame_tag_t ctrl_c2h_tag;

    wire h2c_epoch_matches = control_persona_epoch == upload_persona_epoch &&
                            control_stream_epoch[ctrl_h2c_bank] == upload_stream_epoch;
    wire c2h_epoch_matches = ctrl_c2h_tag.persona_epoch == control_persona_epoch &&
                            ctrl_c2h_tag.stream_epoch == control_stream_epoch[ctrl_c2h_bank];
    wire release_epoch_matches = host_release_tag.persona_epoch == control_persona_epoch &&
                                host_release_tag.stream_epoch == control_stream_epoch[host_release_bank];

    assign core_idle = h2c_core_idle && c2h_core_idle;
    assign core_fault = h2c_fault || c2h_fault;
    assign control_dma_idle = reservation_idle && h2c_control_idle && c2h_control_idle;
    assign capture_claim = ctrl_c2h_granted ? 2'b01 << ctrl_c2h_bank : 2'd0;

    always_ff @(posedge core_clk or negedge reset_n) begin
        if (!reset_n) core_reset <= 0;
        else core_reset <= {core_reset[0], 1'b1};
    end

    always_ff @(posedge control_clk or negedge reset_n) begin
        if (!reset_n) control_reset <= 0;
        else control_reset <= {control_reset[0], 1'b1};
    end

    hawkeye_dma_slot_cdc_channel #(.IDENTITY_WIDTH(H2C_IDENTITY_WIDTH)) upload_link (
        .core_clk, .control_clk, .reset_n, .core_run_n, .control_run_n,
        .core_acquire_enable(legacy_idle), .reserve_valid(h2c_reserve),
        .identity({h2c_bank, h2c_slot, h2c_length}), .reserve_granted(h2c_granted), .grant_data(), .raw_grant_data(),
        .finish_valid(h2c_release), .finish_ok(h2c_release_ok), .finish_ready(h2c_released),
        .core_idle(h2c_core_idle), .core_fault(h2c_fault),
        .control_reserve(ctrl_h2c_reserve), .control_finish(ctrl_h2c_finish), .control_finish_ok(ctrl_h2c_finish_ok),
        .control_identity({ctrl_h2c_bank, ctrl_h2c_slot, ctrl_h2c_length}),
        .control_granted(ctrl_h2c_granted), .control_finished(ctrl_h2c_finished), .control_grant_data(1'b0),
        .control_idle(h2c_control_idle)
    );

    hawkeye_dma_slot_cdc_channel #(.IDENTITY_WIDTH(C2H_IDENTITY_WIDTH), .GRANT_WIDTH(33)) download_link (
        .core_clk, .control_clk, .reset_n, .core_run_n, .control_run_n,
        .core_acquire_enable(legacy_idle), .reserve_valid(c2h_reserve), .identity({c2h_bank, c2h_tag}),
        .reserve_granted(c2h_granted), .grant_data({c2h_slot, c2h_length}),
        .raw_grant_data({unused_marker_slot, c2h_marker_length}),
        .finish_valid(c2h_release), .finish_ok(c2h_release_ok), .finish_ready(c2h_released),
        .core_idle(c2h_core_idle), .core_fault(c2h_fault),
        .control_reserve(ctrl_c2h_reserve), .control_finish(ctrl_c2h_finish), .control_finish_ok(ctrl_c2h_finish_ok),
        .control_identity({ctrl_c2h_bank, ctrl_c2h_tag}), .control_granted(ctrl_c2h_granted),
        .control_finished(ctrl_c2h_finished), .control_grant_data({ctrl_c2h_slot, ctrl_c2h_length}),
        .control_idle(c2h_control_idle)
    );

    always_ff @(posedge control_clk or negedge control_run_n) begin
        if (!control_run_n) begin
            upload_persona_epoch <= 0;
            upload_stream_epoch <= 0;
        end else if (ctrl_h2c_granted) begin
            upload_persona_epoch <= control_persona_epoch;
            upload_stream_epoch <= control_stream_epoch[ctrl_h2c_bank];
        end
    end

    hawkeye_dma_slot_reservation slots (
        .clk(control_clk), .reset_n(control_run_n), .isolated, .acquire_enable,
        .active_banks, .input_slot_free, .lease_valid, .lease_length, .lease_tag,
        .h2c_reserve(ctrl_h2c_reserve), .h2c_bank(ctrl_h2c_bank), .h2c_slot(ctrl_h2c_slot),
        .h2c_length(ctrl_h2c_length), .h2c_granted(ctrl_h2c_granted), .h2c_finish(ctrl_h2c_finish),
        .h2c_finish_ok(ctrl_h2c_finish_ok && h2c_epoch_matches), .h2c_finished(ctrl_h2c_finished),
        .upload_publish, .upload_publish_target, .upload_publish_bytes, .input_tainted,
        .c2h_reserve(ctrl_c2h_reserve && c2h_epoch_matches), .c2h_bank(ctrl_c2h_bank), .c2h_tag(ctrl_c2h_tag),
        .c2h_granted(ctrl_c2h_granted), .c2h_slot(ctrl_c2h_slot), .c2h_length(ctrl_c2h_length),
        .c2h_finish(ctrl_c2h_finish), .c2h_finish_ok(ctrl_c2h_finish_ok && c2h_epoch_matches),
        .c2h_finished(ctrl_c2h_finished), .host_release(host_release && release_epoch_matches),
        .host_release_bank, .host_release_tag, .host_release_accepted, .dma_slot_block, .dma_idle(reservation_idle)
    );
endmodule
