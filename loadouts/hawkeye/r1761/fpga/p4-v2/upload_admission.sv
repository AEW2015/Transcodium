// Private control/PCIe grant crossing and explicit codec packet source binding.
module upload_admission import p4_three_slot_lease_pkg::*; #(
    parameter int SLOT_COUNT=3
) (
    input logic control_clk, core_clk, reset_n,
    input logic offer_valid,
    input owner_t offer_owner,
    input logic [63:0] offer_base,
    input logic [31:0] offer_span,
    output logic offer_ready, offer_rejected,
    output logic ledger_upload_valid,
    input logic ledger_upload_grant,
    input logic [1:0] ledger_upload_slot,
    input logic [31:0] ledger_upload_length,
    output logic ledger_upload_claim,
    output logic cmd_valid,
    input logic cmd_ready,
    output owner_t cmd_owner,
    output logic [63:0] cmd_base,
    output logic [31:0] cmd_span, cmd_length,
    input logic ledger_terminal_taken, ledger_retire_accepted,
    input logic [2:0] ledger_status,
    input owner_t ledger_notice_owner,
    input logic codec_valid, codec_ready,
    input owner_t codec_owner,
    output logic ledger_codec_take,
    input logic ledger_codec_take_accepted,
    output logic codec_submit,
    output logic [63:0] codec_packet, codec_scratch_y, codec_scratch_uv, codec_output,
    output logic [31:0] codec_length
);
    typedef struct packed {
        owner_t owner;
        logic [63:0] base;
        logic [31:0] span, length;
    } descriptor_t;
    descriptor_t control_command, core_command;
    owner_t slot_owner[3];
    logic [31:0] slot_length[3];
    logic [2:0] fenced, terminal_ok;
    logic request_ready, reply_ready, reply_valid, map_valid;
    // The upper 32 bits must all be one for a span to cause overflow.
    wire wraps=(&offer_base[63:32]) && offer_base[31:0] > ~offer_span;
    wire basic_shape=int'(offer_owner.slot)<SLOT_COUNT && offer_base!=0 &&
                     offer_base[4:0]==0 && !wraps;
    wire grant_shape=ledger_upload_slot==offer_owner.slot && ledger_upload_length!=0 &&
                     ledger_upload_length<=32'h003fff80 && ledger_upload_length<={offer_span[31:5],5'd0};

    assign offer_ready=offer_valid && request_ready;
    assign ledger_upload_valid=offer_ready && basic_shape;
    assign ledger_upload_claim=ledger_upload_valid && ledger_upload_grant && grant_shape;
    assign offer_rejected=offer_ready && !ledger_upload_claim;
    assign control_command='{offer_owner,offer_base,offer_span,ledger_upload_length};
    assign {cmd_owner,cmd_base,cmd_span,cmd_length}=core_command;

    hawkeye_transaction_cdc #(.REQUEST_WIDTH($bits(descriptor_t)),.RESPONSE_WIDTH(1)) command_link (
        .source_clk(control_clk),.target_clk(core_clk),.reset_n,
        .source_request_valid(ledger_upload_claim),.source_request_ready(request_ready),.source_request(control_command),
        .source_response_valid(),.source_response_ready(1'b1),.source_response(),
        .target_request_valid(cmd_valid),.target_request_ready(cmd_ready),.target_request(core_command),
        .target_response_valid(reply_valid),.target_response_ready(reply_ready),.target_response(1'b1)
    );
    always_ff @(posedge core_clk or negedge reset_n) begin
        if (!reset_n) reply_valid<=0;
        else if (cmd_valid && cmd_ready) reply_valid<=1;
        else if (reply_ready) reply_valid<=0;
    end

    p4_codec_slot_map codec_map (
        .slot(codec_owner.slot),.valid(map_valid),.packet(codec_packet),.scratch_y(codec_scratch_y),
        .scratch_uv(codec_scratch_uv),.encoded(codec_output)
    );
    assign codec_length=map_valid ? slot_length[codec_owner.slot] : 0;
    assign ledger_codec_take=codec_valid && codec_ready && map_valid &&
                             int'(codec_owner.slot)<SLOT_COUNT && fenced[codec_owner.slot] &&
                             slot_owner[codec_owner.slot]==codec_owner;
    assign codec_submit=ledger_codec_take && ledger_codec_take_accepted;

    always_ff @(posedge control_clk or negedge reset_n) begin
        if (!reset_n) begin
            fenced<=0;
            terminal_ok<=0;
            for (int i=0;i<3;i++) begin
                slot_owner[i]<='0;
                slot_length[i]<=0;
            end
        end else begin
            if (ledger_upload_claim) begin
                slot_owner[offer_owner.slot]<=offer_owner;
                slot_length[offer_owner.slot]<=ledger_upload_length;
                fenced[offer_owner.slot]<=0;
                terminal_ok[offer_owner.slot]<=0;
            end
            if (ledger_terminal_taken && ledger_notice_owner.slot<3 &&
                slot_owner[ledger_notice_owner.slot]==ledger_notice_owner)
                terminal_ok[ledger_notice_owner.slot]<=ledger_status==0;
            if (ledger_retire_accepted && ledger_notice_owner.slot<3 &&
                slot_owner[ledger_notice_owner.slot]==ledger_notice_owner)
                fenced[ledger_notice_owner.slot]<=terminal_ok[ledger_notice_owner.slot];
            if (codec_submit) fenced[codec_owner.slot]<=0;
        end
    end
endmodule
