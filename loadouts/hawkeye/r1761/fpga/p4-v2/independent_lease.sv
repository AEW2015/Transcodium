// Native owners retain a globally unique transport tag within one persona/session.
module p4_three_stream_lease import p4_three_slot_lease_pkg::*; (
    input logic [2:0][31:0] active_stream_epoch,
    input logic [1:0] reserve_stream,
    input logic [31:0] reserve_stream_epoch, reserve_stream_sequence,
    input logic clk, reset_n, enable,
    input logic [31:0] persona_epoch, stream_epoch,

    input logic reserve_valid,
    input owner_t reserve_owner,
    input logic [31:0] reserve_input_length,
    output logic reserve_ready,

    input logic upload_valid,
    input owner_t upload_owner,
    output logic h2c_cmd_valid, h2c_slot_granted,
    input logic h2c_cmd_ready,
    output logic [1:0] h2c_cmd_slot,
    output logic [31:0] h2c_cmd_length,
    input logic h2c_done_valid,
    input logic [2:0] h2c_status,
    output logic h2c_done_ready,
    input logic h2c_retire_valid, h2c_drained,
    input owner_t h2c_retire_owner,
    output logic h2c_retire_accepted,

    input logic codec_take_valid,
    input owner_t codec_take_owner,
    output logic codec_take_accepted,
    input logic codec_fence_valid, codec_fence_ok,
    input owner_t codec_fence_owner,
    input logic [31:0] codec_output_length,
    output logic codec_fence_accepted,

    input logic download_valid,
    input owner_t download_owner,
    output logic c2h_cmd_valid, c2h_lease_granted,
    input logic c2h_cmd_ready,
    output logic [1:0] c2h_lease_slot,
    output logic [31:0] c2h_lease_length,
    output logic [27:0] c2h_marker_lines,
    input logic c2h_done_valid,
    input logic [2:0] c2h_status,
    output logic c2h_done_ready,
    input logic c2h_retire_valid, c2h_drained,
    input owner_t c2h_retire_owner,
    output logic c2h_retire_accepted,

    input logic marker_valid,
    input owner_t marker_owner,
    output logic marker_accepted,
    input logic release_valid,
    input owner_t release_owner,
    output logic release_accepted,
    input logic cancel_valid,
    input owner_t cancel_owner,
    output logic cancel_accepted,
    input logic discard_valid, backend_quiesced,
    input owner_t discard_owner,
    output logic discard_accepted,
    output logic [2:0] occupied, canceled,
    output logic h2c_debt, c2h_debt,
    output owner_t h2c_owner, c2h_owner
);
    import hawkeye_frame_pkg::*;
    localparam logic [31:0] MAX_INPUT = 32'h003fff80;
    localparam logic [31:0] MAX_OUTPUT = 32'h004c0000;
    typedef enum logic [2:0] {FREE, RESERVED, UPLOADING, READY, CODING, FENCED, DOWNLOADING, RETIRED} phase_t;
    phase_t phase [3];
    frame_tag_t tags [3];
    logic [31:0] input_length [3], output_length [3];
    logic [27:0] output_marker_lines [3];
    wire [27:0] fenced_marker_lines = {1'b0, codec_output_length[31:5]} +
                                     28'(|codec_output_length[4:0]);
    logic [2:0] marker_seen;
    logic h2c_terminal, c2h_terminal, h2c_ok, c2h_ok;
    logic watermark_valid;
    frame_tag_t watermark;
    logic [1:0] stream_index [3];
    logic [31:0] logical_epoch [3], logical_sequence [3];
    logic [2:0] stream_watermark_valid;
    logic [31:0] stream_watermark_epoch [3], stream_watermark_sequence [3];
    logic download_oldest;

    function automatic logic stream_live(input logic [1:0] slot);
        return logical_epoch[slot] == active_stream_epoch[stream_index[slot]];
    endfunction

    function automatic logic live(input owner_t owner);
        return owner.tag.persona_epoch == persona_epoch && owner.tag.stream_epoch == stream_epoch;
    endfunction

    function automatic logic owns_tag(input owner_t owner);
        for (int i = 0; i < 3; i++)
            if (owner.slot == 2'(i) && occupied[i] && tags[i] == owner.tag)
                return 1;
        return 0;
    endfunction

    function automatic logic permitted(input owner_t owner);
        return enable && owns_tag(owner) && live(owner) && stream_live(owner.slot) && !canceled[owner.slot] &&
               !(cancel_accepted && cancel_owner == owner);
    endfunction

    for (genvar i = 0; i < 3; i++)
        assign occupied[i] = phase[i] != FREE;

    assign reserve_ready = reset_n && enable && reserve_valid && reserve_owner.slot < 3 &&
                           live(reserve_owner) && !occupied[reserve_owner.slot] &&
                           !(cancel_valid && cancel_owner == reserve_owner) &&
                           reserve_input_length != 0 && reserve_input_length <= MAX_INPUT &&
                           reserve_stream < 3 &&
                           reserve_stream_epoch == active_stream_epoch[reserve_stream] &&
                           (!stream_watermark_valid[reserve_stream] ||
                            reserve_stream_epoch > stream_watermark_epoch[reserve_stream] ||
                            (reserve_stream_epoch == stream_watermark_epoch[reserve_stream] &&
                             reserve_stream_sequence > stream_watermark_sequence[reserve_stream])) &&
                           (!watermark_valid ||
                            ((watermark.persona_epoch != persona_epoch || watermark.stream_epoch != stream_epoch) ?
                             occupied == 0 : reserve_owner.tag.sequence_id > watermark.sequence_id));

    assign cancel_accepted = reset_n && cancel_valid && owns_tag(cancel_owner) && !canceled[cancel_owner.slot];
    assign h2c_cmd_valid = reset_n && upload_valid && !h2c_debt && permitted(upload_owner) &&
                           phase[upload_owner.slot] == RESERVED;
    assign h2c_slot_granted = h2c_cmd_valid;
    assign h2c_cmd_slot = h2c_cmd_valid ? upload_owner.slot : 0;
    assign h2c_cmd_length = h2c_cmd_valid ? input_length[upload_owner.slot] : 0;
    assign h2c_done_ready = reset_n && h2c_debt && !h2c_terminal;
    assign h2c_retire_accepted = reset_n && h2c_retire_valid && h2c_drained &&
                                 h2c_debt && h2c_terminal && h2c_retire_owner == h2c_owner;

    assign codec_take_accepted = reset_n && codec_take_valid && permitted(codec_take_owner) &&
                                 phase[codec_take_owner.slot] == READY;
    // Accept an exact outstanding codec result during cancel/drain as well.
    // A canceled result cannot expose output or make the slot reusable.
    assign codec_fence_accepted = reset_n && codec_fence_valid && owns_tag(codec_fence_owner) &&
                                  phase[codec_fence_owner.slot] == CODING;

    always_comb begin
        download_oldest = 1;
        for (int i = 0; i < 3; i++)
            if (occupied[i] && stream_index[i] == stream_index[download_owner.slot] &&
                logical_epoch[i] == logical_epoch[download_owner.slot] &&
                logical_sequence[i] < logical_sequence[download_owner.slot])
                download_oldest = 0;
    end

    assign c2h_cmd_valid = reset_n && download_valid && !c2h_debt && permitted(download_owner) &&
                           phase[download_owner.slot] == FENCED && download_oldest;
    assign c2h_lease_granted = c2h_cmd_valid;
    assign c2h_lease_slot = c2h_cmd_valid ? download_owner.slot : 0;
    // The descriptor can check shape independently of the live grant.
    // These fields do not grant ownership and must be qualified by the caller.
    assign c2h_lease_length = download_owner.slot < 3 ? output_length[download_owner.slot] : 0;
    assign c2h_marker_lines = download_owner.slot < 3 ? output_marker_lines[download_owner.slot] : 0;
    assign c2h_done_ready = reset_n && c2h_debt && !c2h_terminal;
    assign c2h_retire_accepted = reset_n && c2h_retire_valid && c2h_drained &&
                                 c2h_debt && c2h_terminal && c2h_retire_owner == c2h_owner;

    assign marker_accepted = reset_n && marker_valid && permitted(marker_owner) &&
                             (phase[marker_owner.slot] == DOWNLOADING || phase[marker_owner.slot] == RETIRED) &&
                             !marker_seen[marker_owner.slot];
    assign release_accepted = reset_n && release_valid && permitted(release_owner) &&
                              phase[release_owner.slot] == RETIRED && marker_seen[release_owner.slot];
    assign discard_accepted = reset_n && discard_valid && backend_quiesced && owns_tag(discard_owner) &&
                              canceled[discard_owner.slot] &&
                              (!h2c_debt || h2c_owner != discard_owner) &&
                              (!c2h_debt || c2h_owner != discard_owner);

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            for (int i = 0; i < 3; i++) begin
                phase[i] <= FREE;
                tags[i] <= '0;
                input_length[i] <= 0;
                output_length[i] <= 0;
                output_marker_lines[i] <= 0;
                stream_index[i] <= 0;
                logical_epoch[i] <= 0;
                logical_sequence[i] <= 0;
                stream_watermark_epoch[i] <= 0;
                stream_watermark_sequence[i] <= 0;
            end
            canceled <= 0;
            marker_seen <= 0;
            h2c_debt <= 0;
            c2h_debt <= 0;
            h2c_terminal <= 0;
            c2h_terminal <= 0;
            h2c_ok <= 0;
            c2h_ok <= 0;
            h2c_owner <= '0;
            c2h_owner <= '0;
            watermark_valid <= 0;
            stream_watermark_valid <= 0;
            watermark <= '0;
        end else begin
            for (int i = 0; i < 3; i++)
                if (occupied[i] && (!stream_live(2'(i)) || !live({2'(i), tags[i]})))
                    canceled[i] <= 1;
            if (reserve_ready) begin
                phase[reserve_owner.slot] <= RESERVED;
                tags[reserve_owner.slot] <= reserve_owner.tag;
                input_length[reserve_owner.slot] <= reserve_input_length;
                output_length[reserve_owner.slot] <= 0;
                output_marker_lines[reserve_owner.slot] <= 0;
                canceled[reserve_owner.slot] <= 0;
                marker_seen[reserve_owner.slot] <= 0;
                watermark <= reserve_owner.tag;
                watermark_valid <= 1;
                stream_index[reserve_owner.slot] <= reserve_stream;
                logical_epoch[reserve_owner.slot] <= reserve_stream_epoch;
                logical_sequence[reserve_owner.slot] <= reserve_stream_sequence;
                stream_watermark_valid[reserve_stream] <= 1;
                stream_watermark_epoch[reserve_stream] <= reserve_stream_epoch;
                stream_watermark_sequence[reserve_stream] <= reserve_stream_sequence;
            end
            if (h2c_cmd_valid && h2c_cmd_ready) begin
                h2c_owner <= upload_owner;
                phase[upload_owner.slot] <= UPLOADING;
                h2c_terminal <= 0;
                h2c_debt <= 1;
            end
            if (h2c_done_valid && h2c_done_ready) begin
                h2c_terminal <= 1;
                h2c_ok <= h2c_status == 0;
            end
            if (h2c_retire_accepted) begin
                h2c_debt <= 0;
                h2c_terminal <= 0;
                phase[h2c_owner.slot] <= READY;
                if (!h2c_ok || !live(h2c_owner))
                    canceled[h2c_owner.slot] <= 1;
            end
            if (codec_take_accepted)
                phase[codec_take_owner.slot] <= CODING;
            if (codec_fence_accepted) begin
                phase[codec_fence_owner.slot] <= FENCED;
                output_length[codec_fence_owner.slot] <= codec_output_length;
                output_marker_lines[codec_fence_owner.slot] <= fenced_marker_lines;
                if (!codec_fence_ok || !live(codec_fence_owner) ||
                    codec_output_length == 0 || codec_output_length > MAX_OUTPUT)
                    canceled[codec_fence_owner.slot] <= 1;
            end
            if (c2h_cmd_valid && c2h_cmd_ready) begin
                c2h_owner <= download_owner;
                phase[download_owner.slot] <= DOWNLOADING;
                c2h_terminal <= 0;
                c2h_debt <= 1;
            end
            if (c2h_done_valid && c2h_done_ready) begin
                c2h_terminal <= 1;
                c2h_ok <= c2h_status == 0;
            end
            if (c2h_retire_accepted) begin
                c2h_debt <= 0;
                c2h_terminal <= 0;
                phase[c2h_owner.slot] <= RETIRED;
                if (!c2h_ok || !live(c2h_owner))
                    canceled[c2h_owner.slot] <= 1;
            end
            if (marker_accepted)
                marker_seen[marker_owner.slot] <= 1;
            if (cancel_accepted)
                canceled[cancel_owner.slot] <= 1;
            if (release_accepted)
                phase[release_owner.slot] <= FREE;
            if (discard_accepted) begin
                phase[discard_owner.slot] <= FREE;
                canceled[discard_owner.slot] <= 0;
            end
        end
    end
endmodule
