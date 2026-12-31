// Private C2H window. Selection is supplied by a mode/range decoder in the shell.
module descriptor_window import p4_three_slot_lease_pkg::*; (
    input logic core_clk, control_clk, reset_n,
    input logic window_select, write_valid, write_full,
    input logic [5:0] word_address,
    input logic [31:0] write_data,
    output logic [31:0] read_data,
    output logic cmd_valid,
    input logic cmd_ready,
    output owner_t cmd_owner,
    output logic [63:0] cmd_host_base,
    output logic [31:0] cmd_host_span, cmd_marker, grant_length,
    output logic [27:0] grant_marker_lines,
    output logic ledger_download_valid,
    output owner_t ledger_download_owner,
    input logic ledger_grant,
    input logic [1:0] ledger_grant_slot,
    input logic [31:0] ledger_grant_length,
    input logic [27:0] ledger_grant_marker_lines,
    output logic ledger_claim_ready
);
    localparam logic [31:0] CAPABILITY=32'h484b0301;
    localparam logic [5:0] GO=8, STATUS=9, CAP=10;
    typedef enum logic [2:0] {EDIT, SEND, WAIT_GRANT, OFFER, REPORT} phase_t;
    typedef struct packed {
        owner_t owner;
        logic [63:0] base;
        logic [31:0] span;
        logic [31:0] marker;
    } descriptor_t;
    typedef struct packed {
        logic accepted;
        logic [31:0] length;
        logic [27:0] marker_lines;
    } grant_t;

    phase_t phase;
    descriptor_t descriptor, held, crossed_descriptor;
    owner_t control_owner;
    logic [27:0] control_marker_limit;
    logic control_pending;
    grant_t returned, control_reply;
    logic [7:0] written;
    logic rejected, issued;
    logic request_ready, response_valid;
    logic target_valid, target_ready, reply_valid, reply_ready;
    logic [31:0] slot_word;

    wire [64:0] extent_end={1'b0,descriptor.base}+65'(descriptor.span);
    wire valid_shape=written=='1 && slot_word<3 &&
        descriptor.base!=0 && descriptor.base[4:0]==0 && descriptor.span>=32'd36 &&
        !extent_end[64] && descriptor.marker!=0;
    // At least four bytes of host span are guaranteed by valid_shape.
    // Compute the maximum aligned marker line before the live ledger lookup.
    wire [31:0] crossed_marker_bytes=crossed_descriptor.span-32'd4;
    wire [27:0] rounded_grant={1'b0,ledger_grant_length[31:5]}+28'(|ledger_grant_length[4:0]);
    wire grant_ok=ledger_grant && ledger_grant_slot==control_owner.slot &&
        ledger_grant_length!=0 && ledger_grant_length<=32'h004c0000 &&
        ledger_grant_marker_lines==rounded_grant && ledger_grant_marker_lines<=control_marker_limit;

    assign cmd_valid=phase==OFFER && reset_n;
    assign cmd_owner=held.owner;
    assign cmd_host_base=held.base;
    assign cmd_host_span=held.span;
    assign cmd_marker=held.marker;
    always_comb begin
        read_data=0;
        if (window_select) begin
            case (word_address)
                STATUS: read_data={20'd0,written,1'b0,issued,rejected,(phase!=EDIT)};
                CAP: read_data=CAPABILITY;
                default: read_data=0;
            endcase
        end
    end

    // Transfer the lookup keys to local control-clock registers. Evaluate and
    // claim a live ledger grant on the same edge, after the request stage.
    assign target_ready=!control_pending && !reply_valid;
    assign ledger_download_valid=control_pending;
    assign ledger_download_owner=control_owner;
    assign ledger_claim_ready=ledger_download_valid && grant_ok;

    hawkeye_transaction_cdc #(.REQUEST_WIDTH($bits(descriptor_t)),.RESPONSE_WIDTH($bits(grant_t))) grant_crossing (
        .source_clk(core_clk),.target_clk(control_clk),.reset_n,
        .source_request_valid(phase==SEND),.source_request_ready(request_ready),.source_request(held),
        .source_response_valid(response_valid),.source_response_ready(phase==WAIT_GRANT),.source_response(returned),
        .target_request_valid(target_valid),.target_request_ready(target_ready),.target_request(crossed_descriptor),
        .target_response_valid(reply_valid),.target_response_ready(reply_ready),.target_response(control_reply)
    );

    always_ff @(posedge control_clk or negedge reset_n) begin
        if (!reset_n) begin
            control_reply<='0;
            reply_valid<=0;
            control_pending<=0;
            control_owner<='0;
            control_marker_limit<=0;
        end else if (target_valid && target_ready) begin
            control_owner<=crossed_descriptor.owner;
            control_marker_limit<={1'b0,crossed_marker_bytes[31:5]};
            control_pending<=1;
        end else if (control_pending) begin
            control_pending<=0;
            // Only a live grant exposes the looked-up fields in the response.
            control_reply<='{grant_ok,ledger_grant ? ledger_grant_length : 32'd0,
                             ledger_grant ? ledger_grant_marker_lines : 28'd0};
            reply_valid<=1;
        end else if (reply_ready) reply_valid<=0;
    end

    always_ff @(posedge core_clk or negedge reset_n) begin
        if (!reset_n) begin
            phase<=EDIT;
            descriptor<='0;
            held<='0;
            slot_word<=0;
            written<=0;
            rejected<=0;
            issued<=0;
            grant_length<=0;
            grant_marker_lines<=0;
        end else begin
            // Descriptor is stable outside EDIT; sampling every core edge
            // makes GO independent of the wide held-register enable.
            held<=descriptor;
            case (phase)
                EDIT: if (window_select && write_valid) begin
                    if (word_address<8 && write_full) begin
                        written[word_address[2:0]]<=1;
                        case (word_address)
                            0: begin slot_word<=write_data; descriptor.owner.slot<=write_data[1:0]; end
                            1: descriptor.owner.tag.persona_epoch<=write_data;
                            2: descriptor.owner.tag.stream_epoch<=write_data;
                            3: descriptor.owner.tag.sequence_id<=write_data;
                            4: descriptor.base[31:0]<=write_data;
                            5: descriptor.base[63:32]<=write_data;
                            6: descriptor.span<=write_data;
                            7: descriptor.marker<=write_data;
                            default: ;
                        endcase
                    end
                    if (!write_full) begin
                        rejected<=1;
                        if (word_address<8) written[word_address[2:0]]<=0;
                    end
                    if (word_address==GO) begin
                        issued<=0;
                        written<=0;
                        rejected<=!valid_shape || !write_full || write_data!=1;
                        if (valid_shape && write_full && write_data==1) begin
                            phase<=SEND;
                        end
                    end
                end
                SEND: if (request_ready) phase<=WAIT_GRANT;
                WAIT_GRANT: if (response_valid) begin
                    if (returned.accepted) begin
                        grant_length<=returned.length;
                        grant_marker_lines<=returned.marker_lines;
                        phase<=OFFER;
                    end else begin
                        rejected<=1;
                        phase<=EDIT;
                    end
                end
                OFFER: if (cmd_ready) phase<=REPORT;
                // The control BAR consumes the registered copy notice here.
                REPORT: begin
                    phase<=EDIT;
                    issued<=1;
                end
                default: phase<=EDIT;
            endcase
            if (phase!=EDIT && window_select && write_valid) rejected<=1;
        end
    end
endmodule

// Delay the issued notice and all of its metadata by the same core edge.
module p4_copy_launch_notice import p4_three_slot_lease_pkg::*; (
    input logic clk, reset_n, taken,
    input owner_t owner,
    input logic [63:0] host_base,
    input logic [27:0] marker_lines,
    input logic [31:0] cookie,
    output logic reported,
    output owner_t reported_owner,
    output logic [63:0] reported_host_base,
    output logic [27:0] reported_marker_lines,
    output logic [31:0] reported_cookie
);
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) reported <= 0;
        else reported <= taken;
    end

    always_ff @(posedge clk)
        {reported_owner,reported_host_base,reported_marker_lines,reported_cookie} <=
            {owner,host_base,marker_lines,cookie};
endmodule
