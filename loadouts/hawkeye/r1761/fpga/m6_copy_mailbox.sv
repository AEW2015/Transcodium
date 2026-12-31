// One fenced codec head and its exact release across independent clocks.
module m6_copy_mailbox import hawkeye_frame_pkg::*; #(
    parameter bit STABLE_CREDIT_RELEASE = 0
) (
    input logic control_clk, pcie_clk, reset_n,
    input logic control_cancel, pcie_cancel, credits_quarantined,
    output logic control_quarantined, pcie_quarantined,

    input logic out_valid,
    input logic [2:0] out_slot,
    input frame_tag_t out_tag,
    input logic [31:0] out_bytes,
    input logic [63:0] out_addr,
    output logic ack,
    output logic [2:0] ack_slot,
    output frame_tag_t ack_tag,
    input logic ack_ok,

    output logic fence_valid,
    input logic fence_ready,
    output logic [2:0] fence_slot,
    output frame_tag_t fence_tag,
    output logic [31:0] fence_length,
    output logic [63:0] fence_address,
    input logic release_valid,
    output logic release_ready,
    input logic [2:0] release_slot,
    input frame_tag_t release_tag
);
    typedef struct packed {
        logic [2:0] slot;
        frame_tag_t tag;
    } owner_t;
    typedef struct packed {
        owner_t owner;
        logic [31:0] length;
        logic [63:0] address;
    } fence_t;
    typedef enum logic [2:0] {C_REARM, C_EMPTY, C_WAIT_FENCE, C_OWNED, C_WAIT_NEXT} control_phase_t;
    typedef enum logic [2:0] {P_REARM, P_EMPTY, P_OWNED, P_WAIT_ACK, P_WAIT_LOW} pcie_phase_t;
    control_phase_t control_phase;
    pcie_phase_t pcie_phase;
    fence_t head, held_head, fence_message;
    owner_t pcie_owner, credit_release, release_message;
    logic control_protocol_fault, pcie_protocol_fault;
    (* preserve, dont_retime *) logic stop_captured;
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    (* preserve, ASYNC_REG = "TRUE" *)
    logic [1:0] control_stop_sync, pcie_stop_sync;

    // Capture even a sub-cycle fault, then inhibit handshakes locally.
    // The mixed-clock event drives only this asynchronous set input.
    // Coordinated reset must include a PCIe edge before it is released.
    wire stop_event = reset_n && (control_cancel || pcie_cancel || credits_quarantined ||
                                  control_protocol_fault || pcie_protocol_fault);
    always_ff @(posedge pcie_clk or posedge stop_event) begin
        if (stop_event) stop_captured <= 1'b1;
        else if (!reset_n) stop_captured <= 1'b0;
    end
    // Both domains use their second synchronizer stage as a local stop.
    // Transaction registers keep their data while handshakes are blocked.
    always_ff @(posedge control_clk or negedge reset_n) begin
        if (!reset_n) control_stop_sync <= '0;
        else control_stop_sync <= {control_stop_sync[0], stop_captured};
    end
    always_ff @(posedge pcie_clk or negedge reset_n) begin
        if (!reset_n) pcie_stop_sync <= '0;
        else pcie_stop_sync <= {pcie_stop_sync[0], stop_captured};
    end

    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [1:0] control_reset = 0, pcie_reset = 0;
    always_ff @(posedge control_clk or negedge reset_n) begin
        if (!reset_n) control_reset <= 0;
        else control_reset <= {control_reset[0], 1'b1};
    end
    always_ff @(posedge pcie_clk or negedge reset_n) begin
        if (!reset_n) pcie_reset <= 0;
        else pcie_reset <= {pcie_reset[0], 1'b1};
    end

    assign control_quarantined = reset_n && control_stop_sync[1];
    assign pcie_quarantined = reset_n && pcie_stop_sync[1];
    assign head = '{{out_slot, out_tag}, out_bytes, out_addr};
    assign credit_release = '{release_slot, release_tag};

    logic fence_send_ready, fence_receipt, fence_offer;
    logic fence_reply, fence_return_ready;
    logic release_send_ready, release_receipt, release_offer;
    logic release_reply, release_return_ready;

    wire head_shape_ok = out_slot < 6 && out_bytes != 0 && out_bytes <= 32'h004c_0000 &&
                         out_addr[4:0] == 0;
    wire control_holds_head = control_phase == C_WAIT_FENCE || control_phase == C_OWNED;
    wire wrong_head = (control_phase == C_EMPTY && out_valid && !head_shape_ok) ||
                      (control_holds_head && (!out_valid || head != held_head)) ||
                      (control_phase == C_WAIT_NEXT && out_valid &&
                       head.owner == held_head.owner && head != held_head);
    wire wrong_control_release = release_offer &&
        (!control_holds_head || release_message != held_head.owner);
    wire control_bad = wrong_head || wrong_control_release;

    logic release_owner_matches;
    if (STABLE_CREDIT_RELEASE) begin : held_credit
        // Copy credits hold their fenced tag until the release handshake.
        // Both owners are fixed several edges before release_valid can rise.
        always_ff @(posedge pcie_clk) release_owner_matches <= credit_release == pcie_owner;
    end else begin : live_credit
        assign release_owner_matches = credit_release == pcie_owner;
    end
    wire wrong_pcie_release =
        (pcie_phase == P_EMPTY && release_valid) ||
        ((pcie_phase == P_OWNED || pcie_phase == P_WAIT_ACK || pcie_phase == P_WAIT_LOW) &&
         release_valid && !release_owner_matches) ||
        (pcie_phase == P_WAIT_ACK && !release_valid);
    wire control_allow = control_reset[1] && !control_quarantined && !control_bad;
    wire pcie_live = pcie_reset[1] && !pcie_quarantined;
    wire pcie_allow = pcie_live && !wrong_pcie_release;

    wire publish_head = control_allow && control_phase == C_EMPTY && out_valid;
    wire accept_fence_receipt = control_allow && control_phase == C_WAIT_FENCE;
    // Credit fence validation can suppress its release output. Keep that
    // output out of the fence-valid path to avoid a combinational loop.
    // The credit interface only asserts release_valid after accepting a fence.
    assign fence_valid = pcie_live && pcie_phase == P_EMPTY && fence_offer;
    assign fence_slot = fence_message.owner.slot;
    assign fence_tag = fence_message.owner.tag;
    assign fence_length = fence_message.length;
    assign fence_address = fence_message.address;
    wire take_fence = fence_valid && fence_ready;

    wire exact_release = pcie_live && release_valid && release_owner_matches;
    wire request_release = exact_release && pcie_phase == P_OWNED;
    assign release_ready = exact_release && pcie_phase == P_WAIT_ACK && release_receipt;
    wire take_release = release_valid && release_ready;
    assign ack = control_allow && control_phase == C_OWNED && release_offer;
    assign ack_slot = release_message.slot;
    assign ack_tag = release_message.tag;
    wire take_ack = ack && ack_ok;

    // Replies originate only from the accepting edge in the receiving domain.
    hawkeye_transaction_cdc #(.REQUEST_WIDTH($bits(fence_t)), .RESPONSE_WIDTH(1)) send_fence (
        .source_clk(control_clk), .target_clk(pcie_clk), .reset_n,
        .source_request_valid(publish_head), .source_request_ready(fence_send_ready), .source_request(head),
        .source_response_valid(fence_receipt), .source_response_ready(accept_fence_receipt),
        .source_response(),
        .target_request_valid(fence_offer), .target_request_ready(take_fence), .target_request(fence_message),
        .target_response_valid(pcie_allow && fence_reply), .target_response_ready(fence_return_ready),
        .target_response(1'b1)
    );
    // Load the frozen owner while the CDC is idle. Only the checked release
    // handshake below publishes it across the clock boundary.
    hawkeye_transaction_cdc #(.REQUEST_WIDTH($bits(owner_t)), .RESPONSE_WIDTH(1),
        .CAPTURE_REQUEST_WHEN_READY(1'b1)) send_release (
        .source_clk(pcie_clk), .target_clk(control_clk), .reset_n,
        .source_request_valid(request_release), .source_request_ready(release_send_ready),
        .source_request(pcie_owner),
        .source_response_valid(release_receipt), .source_response_ready(take_release),
        .source_response(),
        .target_request_valid(release_offer), .target_request_ready(take_ack), .target_request(release_message),
        .target_response_valid(control_allow && release_reply), .target_response_ready(release_return_ready),
        .target_response(1'b1)
    );

    always_ff @(posedge control_clk or negedge control_reset[1]) begin
        if (!control_reset[1]) begin
            control_phase <= C_REARM;
            held_head <= '0;
            release_reply <= 0;
            control_protocol_fault <= 0;
        end else begin
            if (control_bad) control_protocol_fault <= 1;
            if (control_allow) begin
                if (take_ack) release_reply <= 1;
                else if (release_return_ready) release_reply <= 0;
                case (control_phase)
                    C_REARM: if (!out_valid) control_phase <= C_EMPTY;
                    C_EMPTY: if (publish_head && fence_send_ready) begin
                        held_head <= head;
                        control_phase <= C_WAIT_FENCE;
                    end
                    C_WAIT_FENCE: if (fence_receipt) control_phase <= C_OWNED;
                    C_OWNED: if (take_ack) control_phase <= C_WAIT_NEXT;
                    C_WAIT_NEXT: if (!out_valid || head.owner != held_head.owner)
                        control_phase <= C_EMPTY;
                    default: control_protocol_fault <= 1;
                endcase
            end
        end
    end

    // The request payload is already held in the target half of send_fence.
    // The phase below remains the only validity indication for this owner.
    always_ff @(posedge pcie_clk or negedge pcie_reset[1]) begin
        if (!pcie_reset[1]) pcie_owner <= '0;
        else if (pcie_phase == P_EMPTY) pcie_owner <= fence_message.owner;
    end

    always_ff @(posedge pcie_clk or negedge pcie_reset[1]) begin
        if (!pcie_reset[1]) begin
            pcie_phase <= P_REARM;
            fence_reply <= 0;
            pcie_protocol_fault <= 0;
        end else begin
            if (wrong_pcie_release) pcie_protocol_fault <= 1;
            if (pcie_allow) begin
                if (take_fence) fence_reply <= 1;
                else if (fence_return_ready) fence_reply <= 0;
                case (pcie_phase)
                    P_REARM: if (!release_valid) pcie_phase <= P_EMPTY;
                    P_EMPTY: if (take_fence) pcie_phase <= P_OWNED;
                    P_OWNED: if (request_release && release_send_ready) pcie_phase <= P_WAIT_ACK;
                    P_WAIT_ACK: if (take_release) pcie_phase <= P_WAIT_LOW;
                    P_WAIT_LOW: if (!release_valid) pcie_phase <= P_EMPTY;
                    default: pcie_protocol_fault <= 1;
                endcase
            end
        end
    end
endmodule
