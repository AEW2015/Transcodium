// The sole registered 256-bit transmitter to the native Arria 10 Hard IP.
// Producers present pre-ready packet beats and advance only on *_issue.
module hawkeye_dma_native_tx #(
    parameter bit SAMPLE_IDLE_FRAMING = 1'b0
) (
    input logic clk, reset_n, link_ready, hip_tx_ready,
    input logic legacy_valid, legacy_sop, legacy_eop,
    input logic [1:0] legacy_empty,
    input logic [255:0] legacy_tlp,
    output logic legacy_issue,
    input logic h2c_valid, h2c_offer,
    input logic [255:0] h2c_tlp,
    output logic h2c_issue,
    input logic c2h_valid, c2h_sop, c2h_eop, c2h_offer,
    input logic [1:0] c2h_empty,
    input logic [255:0] c2h_tlp,
    output logic c2h_issue,
    output logic hip_tx_valid, hip_tx_sop, hip_tx_eop,
    output logic [1:0] hip_tx_empty,
    output logic [255:0] hip_tx_tlp
);
    localparam int LEGACY = 0, H2C = 1, C2H = 2;
    logic [2:0] owner;
    wire unowned = owner == 0;
    wire legacy_start = legacy_valid && legacy_sop;
    wire copy_start = c2h_offer && c2h_sop && (!h2c_offer || prefer_c2h);
    wire [2:0] select;
    assign select[LEGACY] = owner[LEGACY] || (unowned && legacy_start);
    assign select[H2C] = owner[H2C] || (unowned && !legacy_start && !copy_start && h2c_offer);
    assign select[C2H] = owner[C2H] || (unowned && !legacy_start && copy_start);
    logic ready_delayed, prefer_c2h;
    logic selected_valid, selected_sop, selected_eop, issued;
    logic [1:0] selected_empty;
    logic [255:0] selected_tlp;

    // The packet owner directly selects each bus, with no binary decode
    // between the arbitration decision and the HIP payload register.
    assign selected_valid = (select[LEGACY] && legacy_valid) ||
                            (select[H2C] && h2c_valid) || (select[C2H] && c2h_valid);
    assign selected_sop = (select[LEGACY] && legacy_sop) ||
                          select[H2C] || (select[C2H] && c2h_sop);
    assign selected_eop = (select[LEGACY] && legacy_eop) ||
                          select[H2C] || (select[C2H] && c2h_eop);
    assign selected_empty = ({2{select[LEGACY]}} & legacy_empty) |
                            ({2{select[H2C]}} & 2'd2) | ({2{select[C2H]}} & c2h_empty);
    assign selected_tlp = ({256{select[LEGACY]}} & legacy_tlp) |
                          ({256{select[H2C]}} & h2c_tlp) | ({256{select[C2H]}} & c2h_tlp);

    // Keep the owner check in the issue path. Invalid offered beats may
    // update the payload register, which the HIP observes only with valid.
    always_ff @(posedge clk) hip_tx_tlp <= selected_tlp;

    assign issued = reset_n && link_ready && ready_delayed && selected_valid;
    // Arbitration is one-hot, including on the beats of a locked packet.
    // Avoid routing another producer's fence checks into this producer's
    // counters. The registered HIP payload and ready latency are unchanged.
    wire grant = reset_n && link_ready && ready_delayed;
    assign legacy_issue = grant && select[LEGACY] && legacy_valid;
    assign h2c_issue = grant && select[H2C] && h2c_valid;
    assign c2h_issue = grant && select[C2H] && c2h_valid;
`ifndef SYNTHESIS
    always @(posedge clk) if (reset_n) begin
        assert ($onehot0(select));
        assert ({c2h_issue, h2c_issue, legacy_issue} == ({3{issued}} & select));
    end
`endif

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            owner <= '0;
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
            // The M6 HIP observes framing only on a valid beat.
            if (SAMPLE_IDLE_FRAMING || issued) begin
                hip_tx_sop <= selected_sop;
                hip_tx_eop <= selected_eop;
                hip_tx_empty <= selected_empty;
            end
            if (issued) begin
                owner <= selected_eop ? '0 : select;
                if (selected_eop && !select[LEGACY])
                    prefer_c2h <= select[H2C];
            end
        end
    end
endmodule
