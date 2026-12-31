// Versioned control/ownership doorbell. BAR request and host marker proof
// cross together before any mutation of codec-domain ownership.
module p4_v2_control_bar import p4_three_slot_lease_pkg::*; (
    input logic core_clk,control_clk,reset_n,
    input logic selected,write_valid,
    input logic [3:0] word_address,
    input logic [31:0] write_data,
    output logic [31:0] read_data,
    input logic [31:0] persona_epoch,
    input logic bank_admit,bank_core_admit,bank_quarantined,
    input logic copy_taken,
    input owner_t copy_owner,
    input logic [63:0] copy_host_base,
    input logic [27:0] copy_marker_lines,
    input logic [31:0] copy_cookie,
    output logic reserve_valid,
    input logic reserve_ready,
    output owner_t reserve_owner,
    output logic [1:0] reserve_stream,
    output logic [31:0] reserve_epoch,reserve_sequence,packet_length,
    output logic upload_valid,
    input logic upload_ready,upload_rejected,upload_debt,copy_debt,
    output owner_t upload_owner,
    output logic [63:0] upload_base,
    output logic [31:0] upload_span,
    output logic codec_valid,
    input logic codec_submit,
    output owner_t codec_owner,
    input logic fence_valid,fence_ok,fence_taken,
    input owner_t fence_owner,
    input logic [31:0] fence_bytes,
    output logic marker_valid, release_valid,
    output owner_t marker_owner,release_owner,
    input logic marker_accepted,release_accepted,writer_release_accepted,
    output logic quiesce,
    input logic quiesced,
    input logic [2:0] occupied
);
    localparam logic [31:0] CAPABILITY=32'h484b0402;
    localparam logic [31:0] LAST_NATIVE=32'hffffffe0;
    localparam logic [3:0] GO=10, STATUS=11, CAP=12, VALUE=13;
    localparam logic [2:0] UPLOAD=1, ACK=2, QUIESCE=3, QUERY=4, CODEC=5, DRAIN_STATE=6;
    localparam logic [3:0] BAD_SHAPE=1, UNAVAILABLE=2, STALE=3, BACKEND=4;
    typedef struct packed {
        logic [2:0] op;
        logic [1:0] slot,stream;
        logic [31:0] native_seq,logical_epoch,logical_seq,length;
        logic [63:0] address;
        logic [31:0] span,cookie;
    } command_t;
    typedef struct packed {
        logic [3:0] error;
        logic [31:0] value;
    } reply_t;
    typedef enum logic [1:0] {EDIT,SEND,WAIT_REPLY} core_state_t;
    typedef enum logic [2:0] {IDLE,RESERVE,TRANSFER,DISPATCH,WAIT_FENCE,MARK,RELEASE} control_state_t;
    core_state_t core_state;
    control_state_t control_state;
    command_t staged,held,incoming,current,committed_body;
    // The qualified address drives only this one-hot valid and written[].
    // Back-to-back GO and ACK checks see the immediately preceding word.
    (* preserve *) logic [9:0] last_word;
    logic [31:0] last_data;
    logic [31:0] committed_slot, committed_stream;
    // The three MSBs of command_t are the doorbell opcode.
    localparam int BODY_WIDTH=$bits(command_t)-3;
    reply_t returned,reply;
    logic [9:0] written;
    logic [31:0] slot_word,stream_word,status_value;
    logic [31:0] next_native,unreserved_native;
    logic native_exhausted;
    logic [3:0] status_error;
    logic mutation,done,request_ready,response_valid,target_valid,target_ready,reply_ready,reply_valid;
    logic [2:0] prior_copy_valid,admitted,result_fenced,result_terminal,codec_started;
    owner_t prior_copy_owner[3],admitted_owner[3];
    logic [63:0] prior_copy_marker[3];
    logic [31:0] prior_copy_cookie[3],output_length[3];

    // A 32-bit span can overflow only through an all-ones upper half.
    wire host_wrap=(&staged.address[63:32]) && staged.address[31:0] > ~staged.span;
    wire [64:0] marked_address={1'b0,copy_host_base}+{32'd0,copy_marker_lines,5'd0};
    wire address_shape=staged.address!=0 && staged.address[4:0]==0 &&
         staged.length!=0 && staged.length<=32'h003fff80 && staged.span<=32'h00400000 &&
         staged.length<={staged.span[31:5],5'd0} && !host_wrap;
    wire slot_shape=slot_word<3;
    wire exact_current=admitted[current.slot] && admitted_owner[current.slot]==codec_owner;
    wire exact_incoming=incoming.slot<3 && admitted[incoming.slot] &&
        admitted_owner[incoming.slot]==owner_t'({incoming.slot,persona_epoch,32'd0,incoming.native_seq});
    logic valid_command;

    always_comb begin
        valid_command=0;
        case (write_data)
            32'(UPLOAD): valid_command=(written[8:0]==9'b111111101) && slot_shape && stream_word<3 && address_shape;
            32'(ACK): valid_command=slot_shape && (written&10'b1011000011)==10'b1011000011 &&
                                   prior_copy_valid[staged.slot] &&
                                   prior_copy_owner[staged.slot].tag.sequence_id==staged.native_seq &&
                                   prior_copy_marker[staged.slot]==staged.address &&
                                   prior_copy_cookie[staged.slot]==staged.cookie;
            32'(CODEC),32'(QUERY): valid_command=slot_shape && (&written[1:0]);
            32'(QUIESCE),32'(DRAIN_STATE): valid_command=1;
            default: ;
        endcase
    end
    always_comb begin
        read_data=0;
        if (selected) case (word_address)
            STATUS: read_data={24'd0,mutation,status_error,1'b0,done,(core_state!=EDIT)};
            CAP: read_data=CAPABILITY;
            VALUE: read_data=status_value;
            default: ;
        endcase
    end

    always_comb begin
        staged=committed_body;
        slot_word=last_word[0] ? last_data : committed_slot;
        stream_word=last_word[2] ? last_data : committed_stream;
        if (last_word[0]) staged.slot=last_data[1:0];
        if (last_word[1]) staged.native_seq=last_data;
        if (last_word[2]) staged.stream=last_data[1:0];
        if (last_word[3]) staged.logical_epoch=last_data;
        if (last_word[4]) staged.logical_seq=last_data;
        if (last_word[5]) staged.length=last_data;
        if (last_word[6]) staged.address[31:0]=last_data;
        if (last_word[7]) staged.address[63:32]=last_data;
        if (last_word[8]) staged.span=last_data;
        if (last_word[9]) staged.cookie=last_data;
    end

    always_ff @(posedge core_clk or negedge reset_n) begin
        if (!reset_n) begin
            core_state<=EDIT;
            committed_body<='0; held<='0; written<=0; committed_slot<=0; committed_stream<=0;
            last_word<=0; last_data<=0;
            status_value<=0; status_error<=0; done<=0; mutation<=0; prior_copy_valid<=0;
            for (int i=0;i<3;i++) begin
                prior_copy_owner[i]<='0; prior_copy_marker[i]<=0; prior_copy_cookie[i]<=0;
            end
        end else begin
            last_data<=write_data;
            for (int word=0; word<10; word++)
                last_word[word]<=core_state==EDIT && selected && write_valid && word_address==4'(word);
            if (last_word[0]) committed_slot<=last_data;
            if (last_word[2]) committed_stream<=last_data;
            if (last_word[0]) committed_body.slot<=last_data[1:0];
            if (last_word[1]) committed_body.native_seq<=last_data;
            if (last_word[2]) committed_body.stream<=last_data[1:0];
            if (last_word[3]) committed_body.logical_epoch<=last_data;
            if (last_word[4]) committed_body.logical_seq<=last_data;
            if (last_word[5]) committed_body.length<=last_data;
            if (last_word[6]) committed_body.address[31:0]<=last_data;
            if (last_word[7]) committed_body.address[63:32]<=last_data;
            if (last_word[8]) committed_body.span<=last_data;
            if (last_word[9]) committed_body.cookie<=last_data;
            // The staged words can change only in EDIT. At the GO edge
            // they already include the previous edge's final posted write.
            // During SEND and WAIT_REPLY, repeated samples are identical.
            // Keep the live BAR decode off the wide snapshot register enable.
            held[BODY_WIDTH-1:0]<=staged[BODY_WIDTH-1:0];
            if (copy_taken && copy_owner.slot<3 && !marked_address[64]) begin
                prior_copy_valid[copy_owner.slot]<=1;
                prior_copy_owner[copy_owner.slot]<=copy_owner;
                prior_copy_marker[copy_owner.slot]<=marked_address[63:0];
                prior_copy_cookie[copy_owner.slot]<=copy_cookie;
            end
            case (core_state)
                EDIT: if (selected && write_valid) begin
                    if (word_address<10) written[word_address]<=1;
                    case (word_address)
                        GO: begin
                            written<=0; status_value<=0; mutation<=0;
                            status_error<=valid_command ? 4'd0 : BAD_SHAPE;
                            done<=!valid_command;
                            // Capture only the opcode here. Invalid GO still
                            // reports BAD_SHAPE locally and never starts SEND.
                            held.op<=write_data[2:0];
                            if (valid_command) begin
                                core_state<=SEND;
                            end
                        end
                        default: ;
                    endcase
                end
                SEND: if (request_ready) core_state<=WAIT_REPLY;
                WAIT_REPLY: if (response_valid) begin
                    if (!bank_core_admit && (held.op==UPLOAD || held.op==ACK || held.op==CODEC || held.op==QUERY)) begin
                        status_error<=BACKEND;
                        status_value<=0;
                    end else begin
                        status_error<=returned.error;
                        status_value<=returned.value;
                    end
                    done<=1;
                    if (held.op==ACK && bank_core_admit && returned.error==0) prior_copy_valid[held.slot]<=0;
                    core_state<=EDIT;
                end
                default: core_state<=EDIT;
            endcase
            if (core_state!=EDIT && selected && write_valid) mutation<=1;
        end
    end

    assign target_ready=control_state==IDLE && !reply_valid;
    hawkeye_transaction_cdc #(.REQUEST_WIDTH($bits(command_t)),.RESPONSE_WIDTH($bits(reply_t))) link (
        .source_clk(core_clk),.target_clk(control_clk),.reset_n,
        .source_request_valid(core_state==SEND),.source_request_ready(request_ready),.source_request(held),
        .source_response_valid(response_valid),.source_response_ready(core_state==WAIT_REPLY),.source_response(returned),
        .target_request_valid(target_valid),.target_request_ready(target_ready),.target_request(incoming),
        .target_response_valid(reply_valid),.target_response_ready(reply_ready),.target_response(reply)
    );

    // The reservation proposes the next ID. Only the actual ledger handshake
    // commits it, and TRANSFER uses the exact committed owner.
    assign reserve_owner='{current.slot,'{persona_epoch,32'd0,
        current.native_seq}};
    assign {upload_owner,codec_owner,marker_owner,release_owner}={reserve_owner,reserve_owner,reserve_owner,reserve_owner};
    assign {reserve_stream,reserve_epoch,reserve_sequence,packet_length,upload_base,upload_span}=
           {current.stream,current.logical_epoch,current.logical_seq,current.length,current.address,current.span};
    assign reserve_valid=control_state==RESERVE;
    assign upload_valid=control_state==TRANSFER && !upload_debt;
    assign codec_valid=control_state==DISPATCH && exact_current;
    assign marker_valid=control_state==MARK && !copy_debt;
    assign release_valid=control_state==RELEASE;

    always_ff @(posedge control_clk or negedge reset_n) begin
        if (!reset_n) begin
            current<='0; reply<='0; reply_valid<=0; control_state<=IDLE; quiesce<=0;
            next_native<=32'd10; native_exhausted<=0; unreserved_native<=0;
            admitted<=0; result_fenced<=0; result_terminal<=0; codec_started<=0;
            for (int i=0;i<3;i++) begin admitted_owner[i]<='0; output_length[i]<=0; end
        end else begin
            if (reply_ready) reply_valid<=0;
            if (bank_admit && fence_valid && fence_taken && fence_owner.slot<3 && admitted_owner[fence_owner.slot]==fence_owner) begin
                result_fenced[fence_owner.slot]<=fence_ok;
                result_terminal[fence_owner.slot]<=1;
                output_length[fence_owner.slot]<=fence_bytes;
            end
            case (control_state)
                IDLE: if (target_valid && target_ready) begin
                    current<=incoming;
                    reply<='0;
                    case (incoming.op)
                        UPLOAD: if (!bank_admit || quiesce || native_exhausted || upload_debt || occupied[incoming.slot]) begin
                                    reply.error<=UNAVAILABLE; reply_valid<=1;
                                end
                                else begin
                                    // Propose the next owner at IDLE exit. Consume the
                                    // ID only when the ledger accepts the reservation.
                                    unreserved_native<=incoming.native_seq;
                                    current.native_seq<=next_native;
                                    control_state<=RESERVE;
                                end
                        ACK, CODEC, QUERY: if (!bank_admit) begin reply.error<=UNAVAILABLE; reply_valid<=1; end
                            else if (!exact_incoming) begin reply.error<=STALE; reply_valid<=1; end
                            else if (incoming.op==ACK) control_state<=MARK;
                            else if (incoming.op==CODEC) begin
                                if(codec_started[incoming.slot]) begin reply.error<=UNAVAILABLE; reply_valid<=1; end
                                else control_state<=DISPATCH;
                            end
                            else control_state<=WAIT_FENCE;
                        QUIESCE: begin quiesce<=1; reply_valid<=1; end
                        DRAIN_STATE: begin reply.value<={26'd0,bank_admit,bank_quarantined,quiesced,occupied}; reply_valid<=1; end
                        default: begin reply.error<=BAD_SHAPE; reply_valid<=1; end
                    endcase
                end
                RESERVE: begin
                    if (reserve_ready) begin
                        admitted[current.slot]<=1;
                        admitted_owner[current.slot]<=reserve_owner;
                        if (next_native==LAST_NATIVE) native_exhausted<=1;
                        else next_native<=next_native+1'b1;
                        result_fenced[current.slot]<=0;
                        result_terminal[current.slot]<=0; codec_started[current.slot]<=0;
                        control_state<=TRANSFER;
                    end else begin
                        current.native_seq<=unreserved_native;
                        reply.error<=UNAVAILABLE; reply_valid<=1; control_state<=IDLE; end
                end
                TRANSFER, DISPATCH, WAIT_FENCE, MARK, RELEASE: if (!bank_admit) begin
                    reply.error<=BACKEND; reply_valid<=1; control_state<=IDLE;
                end else case (control_state)
                TRANSFER: if (upload_valid && upload_ready) begin
                    if (upload_rejected) reply.error<=BACKEND;
                    else reply.value<=current.native_seq;
                    reply_valid<=1; control_state<=IDLE;
                end
                DISPATCH: if (codec_submit) begin codec_started[current.slot]<=1; reply_valid<=1; control_state<=IDLE; end
                WAIT_FENCE: if(result_terminal[current.slot]) begin
                    if(result_fenced[current.slot]) reply.value<=output_length[current.slot];
                    else reply.error<=BACKEND; reply_valid<=1; control_state<=IDLE;
                end
                MARK: if (marker_valid) begin
                    if(marker_accepted) control_state<=RELEASE;
                    else begin reply.error<=UNAVAILABLE; reply_valid<=1; control_state<=IDLE; end
                end
                RELEASE: begin
                    if (release_accepted && writer_release_accepted) begin
                        admitted[current.slot]<=0; result_fenced[current.slot]<=0;
                        reply_valid<=1; control_state<=IDLE;
                    end else begin reply.error<=BACKEND; reply_valid<=1; control_state<=IDLE; end
                end
                default: control_state<=IDLE;
                endcase
                default: control_state<=IDLE;
            endcase
        end
    end
endmodule
