// PCIe clock. The parent routes only the new private capability to this window.
// All multibit inputs are local or must be delivered as coherent transactions.
module m6_bar_window import hawkeye_frame_pkg::*; #(
    parameter bit STAGED_BAR_DECODE = 0,
    parameter bit STAGED_TERMINAL_OWNER = 0
) (
    input logic clk, reset_n, enable, interlock_ok, abort,
    input logic [31:0] persona_epoch, stream_epoch,
    input logic [11:0] offset, early_offset,
    input logic write_valid, write_full,
    input logic [31:0] write_data,
    output logic selected,
    output logic [31:0] read_data,
    // The reserve/upload bridge returns the result of one atomic attempt.
    // ready + accepted means both the slot and H2C descriptor are now held.
    output logic upload_valid,
    input logic upload_ready, upload_accepted,
    output logic [2:0] upload_slot,
    output frame_tag_t upload_tag,
    output logic [31:0] upload_length, upload_span,
    output logic [63:0] upload_base,
    input logic [5:0] occupied,
    input logic codec_idle, upload_idle, copy_idle, memory_idle,
    output logic admission_closed, fault, close_complete, park_ready,
    input logic fence_valid,
    output logic fence_ready,
    input logic [2:0] fence_slot,
    input frame_tag_t fence_tag,
    input logic [31:0] fence_length,
    input logic [63:0] fence_address,
    output logic copy_valid, input logic copy_ready,
    output logic [2:0] copy_slot,
    output frame_tag_t copy_tag,
    output logic [63:0] copy_source, copy_host_base,
    output logic [31:0] copy_length, copy_host_span, copy_cookie,
    output logic [27:0] copy_marker_lines,
    input logic terminal_valid,
    output logic terminal_ready,
    input logic [2:0] terminal_slot, terminal_status,
    input frame_tag_t terminal_tag,
    input logic [31:0] terminal_cookie,
    input logic copy_drained,
    output logic release_valid,
    input logic release_ready,
    output logic [2:0] release_slot,
    output frame_tag_t release_tag
);
    typedef enum logic [3:0] {
        EDIT, CALCULATE, PREFLIGHT, CHECK, RESERVE, SEND_DEST, SEND_ACK, WAIT_RELEASE, REPORT
    } phase_t;
    phase_t phase;
    localparam logic [7:0] OK=0, BAD=1, RETRY=2, STALE=3, FAILED=4;
    localparam logic [7:0] UPLOAD=1, DEST=2, ACK=3, CLOSE=4;
    logic [31:0] slot_word, length, span, cookie, command;
    logic [63:0] base;
    frame_tag_t tag;
    logic [8:0] written, nonzero_fields;
    logic [2:0] next_slot;
    logic [31:0] next_sequence;
    logic advance_upload_order;
    logic [7:0] reply_code;
    logic [2:0] head_state;
    logic active_fence, dest_sent, closed, stopped, armed;
    logic [31:0] session_persona, session_stream;
    logic dest_ready, ack_ready, ack_accepted, busy, quarantined;
    wire [7:0] reg_offset = offset[7:0];
    wire [7:0] opcode = command[7:0];
    wire session_change = armed && (session_persona!=persona_epoch || session_stream!=stream_epoch);
    wire stop = abort || session_change || (armed && (!enable || !interlock_ok));
    assign fault = stop || stopped || quarantined;
    assign admission_closed = closed || fault || !interlock_ok || !enable || !reset_n;
    assign selected = enable && offset[11:8]==4'h8;
    // In the board integration write_valid already includes the window and alignment.
    wire write = enable && write_valid && write_full &&
                 (STAGED_BAR_DECODE || (selected && offset[2:0]==0));
    // The park request uses a separate CSR. No partial descriptor,
    // response, fence, codec task or memory owner can survive the handoff.
    wire empty_window = phase==EDIT && !write && !active_fence &&
        !busy && !fault && enable && reset_n && interlock_ok && !(|occupied) &&
        codec_idle && upload_idle && copy_idle && copy_drained && memory_idle;
    assign park_ready = empty_window && !closed && written==0;
    assign close_complete = empty_window && closed;
    wire usable = reset_n && enable && interlock_ok && !fault;
    // The asynchronous reset forces phase to EDIT. Phase-qualified offers
    // therefore withdraw on reset without routing reset_n into this cone.
    wire offer_permitted = enable && interlock_ok && !fault;
    logic [32:0] span_end_low, padded;
    logic base_aligned, base_high_max, ack_fields_zero, close_fields_zero;
    logic header_ok, tag_shape_ok, upload_shape_ok, upload_order_ok, destination_shape_ok;
    wire at_top = base_high_max && span_end_low[32];
    wire low_end_zero = span_end_low[31:0] == 0;
    wire buffer_ok = base_aligned && (!at_top || low_end_zero);
    // Extent may end at 2^64. An upload must leave its rounded end representable.
    // With span >= padded, both ends coincide there only if span == padded.
    wire upload_wrap = at_top && low_end_zero && {1'b0,span} == padded;
    wire [4:0] field_index = reg_offset[7:3]-5'd14;
    wire owner_ok = slot_word<6 && slot_word[2:0]==copy_slot && tag==copy_tag &&
                    cookie==copy_cookie;
    assign upload_valid = phase==RESERVE && !closed && offer_permitted;
    wire upload_taken = upload_valid && upload_ready && upload_accepted;
    assign upload_slot = slot_word[2:0];
    assign upload_tag = tag;
    assign upload_base = base;
    assign upload_span = span;
    assign upload_length = length;
    m6_copy_credits #(
        .STABLE_BAR_DESTINATION(1'b1), .STAGED_RELEASE_COUNT(1'b1),
        .BAR_OWNER_FIELDS_LOCKED(1'b1), .STAGED_TERMINAL_OWNER(STAGED_TERMINAL_OWNER)
    ) credits (
        .clk,.reset_n,.interlock_ok(interlock_ok && enable),.abort(stop || stopped),
        .persona_epoch,.stream_epoch,.fence_valid,.fence_ready,.fence_slot,.fence_tag,
        .fence_length,.fence_address,
        .host_dest_valid(phase==SEND_DEST && offer_permitted),.host_dest_ready(dest_ready),
        .host_dest_slot(slot_word[2:0]),.host_dest_tag(tag),.host_dest_base(base),.host_dest_span(span),
        .copy_valid,.copy_ready,.copy_slot,.copy_tag,.copy_source,.copy_host_base,
        .copy_length,.copy_host_span,.copy_cookie,.copy_marker_lines,
        .terminal_valid,.terminal_ready,.terminal_slot,.terminal_status,.terminal_tag,.terminal_cookie,
        .copy_drained,.host_ack_valid(phase==SEND_ACK && offer_permitted),.host_ack_ready(ack_ready),
        .host_ack_accepted(ack_accepted),.host_ack_slot(slot_word[2:0]),.host_ack_tag(tag),
        .host_ack_cookie(cookie),.release_valid,.release_ready,.release_slot,.release_tag,
        .busy,.quarantined
    );
    // Decode from the raw mailbox address on the existing address capture
    // edge. The physical BAR snapshot still samples the same response cycle.
    localparam logic [17:0][11:0] ReadOffsets = {
        12'h8e0, 12'h8d8, 12'h8c8, 12'h8c0, 12'h868, 12'h860,
        12'h858, 12'h850, 12'h848, 12'h840, 12'h838, 12'h830,
        12'h828, 12'h820, 12'h818, 12'h810, 12'h808, 12'h800
    };
    logic [17:0] read_hit;
    for (genvar index = 0; index < $bits(read_hit); index++) begin : read_decode
        if (STAGED_BAR_DECODE) begin : staged_address
            always_ff @(posedge clk) read_hit[index] <= early_offset == ReadOffsets[index];
        end else begin : direct_address
            assign read_hit[index] = offset == ReadOffsets[index];
        end
    end

    always_comb begin
        head_state = 0;
        if (active_fence && !fault) begin
            if (!dest_sent) head_state=1;
            else if (release_valid) head_state=4;
            else if (ack_ready) head_state=3;
            else head_state=2;
        end
        read_data=0;
        if (enable) unique case (1'b1)
            read_hit[0]: read_data=32'h484b4d36;
            read_hit[1]: read_data=32'h00010000;
            read_hit[2]: read_data=6;
            read_hit[3]: read_data={29'd0,fault,phase==REPORT,phase!=EDIT && phase!=REPORT};
            read_hit[4]: read_data={26'd0,occupied};
            read_hit[5]: read_data={26'd0,fault,memory_idle,copy_idle && !busy && copy_drained,
                                   upload_idle && phase!=RESERVE,codec_idle,admission_closed};
            read_hit[6]: read_data={29'd0,head_state};
            read_hit[7]: read_data=active_fence ? {29'd0,copy_slot} : 0;
            read_hit[8]: read_data=active_fence ? copy_tag.persona_epoch : 0;
            read_hit[9]: read_data=active_fence ? copy_tag.stream_epoch : 0;
            read_hit[10]: read_data=active_fence ? copy_tag.sequence_id : 0;
            read_hit[11]: read_data=active_fence ? copy_length : 0;
            read_hit[12]: read_data=active_fence ? copy_cookie : 0;
            read_hit[13]: read_data=active_fence ? {4'd0,copy_marker_lines} : 0;
            read_hit[14]: read_data=phase==REPORT ? {command[31:8],reply_code} : 0;
            read_hit[15]: read_data=phase==REPORT ? slot_word : 0;
            read_hit[16]: read_data=persona_epoch;
            read_hit[17]: read_data=stream_epoch;
            default: read_data=0;
        endcase
    end
    task automatic respond(input logic [7:0] result);
        reply_code<=result;
        phase<=REPORT;
    endtask
    // The command fields stay fixed from GO through reply pop.
    always_ff @(posedge clk) begin
        if (phase==CALCULATE) begin
            span_end_low<={1'b0,base[31:0]}+{1'b0,span};
            padded<=({1'b0,length}+33'd31)&~33'd31;
            base_aligned<=base!=0 && base[4:0]==0;
            base_high_max<=&base[63:32];
            ack_fields_zero<=!(|nonzero_fields[7:4]);
            close_fields_zero<=!(|nonzero_fields);
            header_ok<=(&written) && command[31:8]!=0;
            tag_shape_ok<=slot_word<6 && tag.sequence_id<=32'hffffffe0;
        end
        if (phase==PREFLIGHT) begin
            upload_shape_ok<=cookie==0 && length>=36 && length<=32'h003fff80 &&
                             buffer_ok && !upload_wrap && {1'b0,span}>=padded;
            upload_order_ok<=slot_word[2:0]==next_slot && tag.sequence_id==next_sequence;
            destination_shape_ok<=buffer_ok && length!=0 && length<=32'h004c0000 &&
                                  {1'b0,span}>={padded[32:5],5'd4} && cookie!=0;
        end
    end

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            advance_upload_order<=0;
            next_slot<=0;
            next_sequence<=0;
        end else begin
            // Upload ownership still changes on upload_taken. The next
            // command cannot reach PREFLIGHT before this update completes.
            advance_upload_order<=upload_taken;
            if (advance_upload_order) begin
                next_slot<=next_slot==5 ? 0 : next_slot+3'd1;
                next_sequence<=next_sequence+1;
            end
        end
    end

    // Only EDIT writes the staging fields. A stopped session can still
    // edit them, exactly as before, but cannot publish a command.
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            written<=0;
            nonzero_fields<=0;
            slot_word<=0; tag<='0; length<=0; base<=0; span<=0; cookie<=0;
        end else if (write) begin
            if (phase==EDIT) begin
                if (reg_offset>=8'h70 && reg_offset<=8'hb0) begin
                    written[field_index[3:0]]<=1;
                    nonzero_fields[field_index[3:0]]<=|write_data;
                end
                case (reg_offset)
                    8'h70: slot_word<=write_data;
                    8'h78: tag.persona_epoch<=write_data;
                    8'h80: tag.stream_epoch<=write_data;
                    8'h88: tag.sequence_id<=write_data;
                    8'h90: length<=write_data;
                    8'h98: base[31:0]<=write_data;
                    8'ha0: base[63:32]<=write_data;
                    8'ha8: span<=write_data;
                    8'hb0: cookie<=write_data;
                    default: begin end
                endcase
            end else if (phase==REPORT && pop_reply) written<=0;
        end
    end

    wire pop_reply = reg_offset==8'hd0 && write_data=={8'd0,command[31:8]};
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            phase<=EDIT;
            command<=0;
            closed<=0; stopped<=0; armed<=0; active_fence<=0; dest_sent<=0;
            session_persona<=0; session_stream<=0; reply_code<=0;
        end else begin
            if (!armed && enable && interlock_ok) begin
                armed<=1;
                session_persona<=persona_epoch;
                session_stream<=stream_epoch;
            end
            if (fault) stopped<=1;
            if (fence_valid && fence_ready) begin
                active_fence<=1;
                dest_sent<=0;
            end
            if (release_valid && release_ready) active_fence<=0;
            if (fault && phase!=EDIT && phase!=REPORT) respond(FAILED);
            else case (phase)
                EDIT: if (write && reg_offset==8'hb8) begin
                    command<=write_data;
                    phase<=CALCULATE;
                end
                CALCULATE: phase<=PREFLIGHT;
                PREFLIGHT: phase<=CHECK;
                CHECK: begin
                    if (!header_ok) respond(BAD);
                    else if (!usable) respond(RETRY);
                    else if (opcode==CLOSE) begin
                        if (close_fields_zero) begin closed<=1; respond(OK); end
                        else respond(BAD);
                    end else if (!tag_shape_ok) respond(BAD);
                    else if (tag.persona_epoch!=persona_epoch || tag.stream_epoch!=stream_epoch)
                        respond(STALE);
                    else case (opcode)
                        UPLOAD: begin
                            if (!upload_shape_ok) respond(BAD);
                            else if (!upload_order_ok) respond(STALE);
                            else if (closed || occupied[next_slot]) respond(RETRY);
                            else phase<=RESERVE;
                        end
                        DEST: begin
                            if (!destination_shape_ok) respond(BAD);
                            else if (!active_fence || dest_sent || !copy_drained) respond(RETRY);
                            else if (!owner_ok || length!=copy_length) respond(STALE);
                            else phase<=SEND_DEST;
                        end
                        ACK: begin
                            if (!ack_fields_zero || cookie==0) respond(BAD);
                            // ACK readiness and release validity decode different credit
                            // states. CHECK already qualified usable and live fault.
                            else if (!active_fence || !dest_sent || !ack_ready) respond(RETRY);
                            else if (!owner_ok) respond(STALE);
                            else phase<=SEND_ACK;
                        end
                        default: respond(BAD);
                    endcase
                end
                RESERVE: if (upload_valid && upload_ready) begin
                    if (upload_accepted) respond(OK);
                    else respond(RETRY);
                end
                SEND_DEST: if (dest_ready) begin dest_sent<=1; respond(OK); end
                SEND_ACK: if (ack_accepted) phase<=WAIT_RELEASE;
                WAIT_RELEASE: if (release_valid && release_ready) respond(OK);
                REPORT: if (write && pop_reply) phase<=EDIT;
                default: begin stopped<=1; respond(FAILED); end
            endcase
        end
    end
endmodule
