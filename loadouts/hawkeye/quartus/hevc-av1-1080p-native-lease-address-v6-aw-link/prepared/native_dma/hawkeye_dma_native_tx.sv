// The sole registered 256-bit transmitter to the native Arria 10 Hard IP.
// Producers present pre-ready packet beats and advance only on *_issue.
module hawkeye_dma_native_tx #(
    parameter bit USE_RAW_PRIORITY = 1'b0
) (
    input logic clk, reset_n, link_ready, hip_tx_ready,
    input logic legacy_valid, legacy_sop, legacy_eop, legacy_data_start,
    input logic [1:0] legacy_empty,
    input logic [255:0] legacy_tlp,
    output logic legacy_issue,
    input logic h2c_valid, h2c_data_offer,
    input logic [255:0] h2c_tlp,
    output logic h2c_issue,
    input logic c2h_valid, c2h_sop, c2h_eop, c2h_data_offer,
    input logic [1:0] c2h_empty,
    input logic [255:0] c2h_tlp,
    output logic c2h_issue,
    output logic hip_tx_valid, hip_tx_sop, hip_tx_eop,
    output logic [1:0] hip_tx_empty,
    output logic [255:0] hip_tx_tlp
);
    typedef enum logic [1:0] {NONE, LEGACY, C2H} owner_t;
    owner_t owner;
    logic ready_delayed, prefer_c2h;

    // Every producer uses the same link qualifier for issue. Raw candidates
    // select the payload while the original arbiter controls visible beats.
    wire data_legacy = owner == LEGACY || (owner == NONE && legacy_data_start);
    wire data_c2h = owner == C2H || (owner == NONE && !data_legacy &&
                                   c2h_data_offer && c2h_sop && (!h2c_data_offer || prefer_c2h));
    // With matched producer qualification, choose from raw offers and
    // apply link/ready qualification to issue instead of packet priority.
    wire select_legacy = USE_RAW_PRIORITY ? data_legacy :
                         owner == LEGACY || (owner == NONE && legacy_valid && legacy_sop);
    wire select_c2h = USE_RAW_PRIORITY ? data_c2h :
                      owner == C2H || (owner == NONE && !select_legacy &&
                                       c2h_valid && c2h_sop && (!h2c_valid || prefer_c2h));
    wire select_h2c = !select_legacy && !select_c2h;
    wire can_issue = reset_n && link_ready && ready_delayed;
    wire issued = legacy_issue || c2h_issue || h2c_issue;
    wire selected_eop = select_legacy ? legacy_eop : select_c2h ? c2h_eop : 1'b1;

    assign legacy_issue = can_issue && select_legacy && legacy_valid;
    assign h2c_issue = can_issue && select_h2c && h2c_valid;
    assign c2h_issue = can_issue && select_c2h && c2h_valid;

    always_ff @(posedge clk)
        hip_tx_tlp <= data_legacy ? legacy_tlp : data_c2h ? c2h_tlp : h2c_tlp;

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            owner <= NONE;
            ready_delayed <= 0;
            prefer_c2h <= 0;
            hip_tx_valid <= 0;
            hip_tx_sop <= 0;
            hip_tx_eop <= 0;
            hip_tx_empty <= 0;
        end else begin
            // The pinned Hard IP's readyLatency is two cycles.
            ready_delayed <= hip_tx_ready;
            hip_tx_valid <= issued;
            if (issued) begin
                owner <= selected_eop ? NONE : select_legacy ? LEGACY : C2H;
                hip_tx_sop <= select_legacy ? legacy_sop : select_c2h ? c2h_sop : 1'b1;
                hip_tx_eop <= selected_eop;
                hip_tx_empty <= select_legacy ? legacy_empty : select_c2h ? c2h_empty : 2'd2;
                if (selected_eop && !select_legacy)
                    prefer_c2h <= select_h2c;
            end
        end
    end
endmodule
