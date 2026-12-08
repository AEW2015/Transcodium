// The sole registered 256-bit transmitter to the native Arria 10 Hard IP.
// Producers present pre-ready packet beats and advance only on *_issue.
module hawkeye_dma_native_tx (
    input logic clk, reset_n, link_ready, hip_tx_ready,
    input logic legacy_valid, legacy_sop, legacy_eop,
    input logic [1:0] legacy_empty,
    input logic [255:0] legacy_tlp,
    output logic legacy_issue,
    input logic h2c_valid,
    input logic [255:0] h2c_tlp,
    output logic h2c_issue,
    input logic c2h_valid, c2h_sop, c2h_eop,
    input logic [1:0] c2h_empty,
    input logic [255:0] c2h_tlp,
    output logic c2h_issue,
    output logic hip_tx_valid, hip_tx_sop, hip_tx_eop,
    output logic [1:0] hip_tx_empty,
    output logic [255:0] hip_tx_tlp
);
    typedef enum logic [1:0] {NONE, LEGACY, H2C, C2H} owner_t;
    owner_t owner, select;
    logic ready_delayed, prefer_c2h;
    logic selected_valid, selected_sop, selected_eop, issued;
    logic [1:0] selected_empty;
    logic [255:0] selected_tlp;

    always_comb begin
        select = owner;
        if (owner == NONE) begin
            if (legacy_valid && legacy_sop)
                select = LEGACY;
            else if (c2h_valid && c2h_sop && (!h2c_valid || prefer_c2h))
                select = C2H;
            else if (h2c_valid)
                select = H2C;
        end
        selected_valid = 0;
        selected_sop = 0;
        selected_eop = 0;
        selected_empty = 0;
        selected_tlp = 0;
        case (select)
            LEGACY: {selected_valid, selected_sop, selected_eop, selected_empty, selected_tlp} =
                    {legacy_valid, legacy_sop, legacy_eop, legacy_empty, legacy_tlp};
            H2C: {selected_valid, selected_sop, selected_eop, selected_empty, selected_tlp} =
                 {h2c_valid, 1'b1, 1'b1, 2'd2, h2c_tlp};
            C2H: {selected_valid, selected_sop, selected_eop, selected_empty, selected_tlp} =
                 {c2h_valid, c2h_sop, c2h_eop, c2h_empty, c2h_tlp};
            default: begin end
        endcase
    end

    assign issued = reset_n && link_ready && ready_delayed && selected_valid;
    assign legacy_issue = issued && select == LEGACY;
    assign h2c_issue = issued && select == H2C;
    assign c2h_issue = issued && select == C2H;

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            owner <= NONE;
            ready_delayed <= 0;
            prefer_c2h <= 0;
            hip_tx_valid <= 0;
            hip_tx_sop <= 0;
            hip_tx_eop <= 0;
            hip_tx_empty <= 0;
            hip_tx_tlp <= 0;
        end else begin
            // The pinned Hard IP's readyLatency is two cycles.
            ready_delayed <= hip_tx_ready;
            hip_tx_valid <= issued;
            if (issued) begin
                owner <= selected_eop ? NONE : select;
                hip_tx_sop <= selected_sop;
                hip_tx_eop <= selected_eop;
                hip_tx_empty <= selected_empty;
                hip_tx_tlp <= selected_tlp;
                if (selected_eop && select != LEGACY)
                    prefer_c2h <= select == H2C;
            end
        end
    end
endmodule
