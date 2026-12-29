`define CENTER_DP13
`define SWITCH13
`define DIST10
`define SYNTHESIS
`define PIPE13
`define PRIMITIVE13
// The native 128-bit stream carries DW0 in bits 31:0. The header
// determines how many DWORDs in the EOP beat belong to the packet.
module tlp_unpack_x4 (
    input  wire         clk, rst_n,
    output wire         in_ready,
    input  wire         in_valid, in_sop, in_eop, in_bad,
    input  wire [1:0]   in_kind,
    input  wire         in_bar0,
    input  wire [127:0] in_data,
    input  wire         out_ready,
    output reg          out_valid, out_sop,
    output wire         out_eop,
    output reg          out_bad,
    output reg  [1:0]   out_kind,
    output reg          out_bar0,
    output wire [31:0]  out_data
);
    reg [127:0] words;
    reg [1:0] packet_last, remaining;
    reg beat_eop;

    // Fmt[0] selects the fourth header DWORD. Fmt[1] indicates payload.
    // Only the low two bits of the length are needed, including for
    // the PCIe zero-length encoding of 1024 DWORDs.
    wire [1:0] header_last = {1'b1, in_data[5]};
    wire [1:0] payload_mod4 = in_data[6] ? in_data[25:24] : 2'b00;
    wire [1:0] first_last = header_last + payload_mod4;
    wire last_word = remaining == 0;

    assign in_ready = !out_valid || (out_ready && last_word);
    assign out_eop = beat_eop && last_word;
    assign out_data = words[31:0];

    always @(posedge clk) begin
        if (!rst_n) begin
            out_valid <= 1'b0;
            packet_last <= 2'b0;
        end else if (in_valid && in_ready) begin
            words <= in_data;
            out_valid <= 1'b1;
            out_sop <= in_sop;
            beat_eop <= in_eop;
            out_bad <= in_bad;
            out_kind <= in_kind;
            out_bar0 <= in_bar0;
            if (in_sop)
                packet_last <= first_last;
            remaining <= in_eop ? (in_sop ? first_last : packet_last) : 2'd3;
        end else if (out_valid && out_ready) begin
            words <= {32'b0, words[127:32]};
            out_sop <= 1'b0;
            remaining <= remaining - 1'b1;
            if (last_word)
                out_valid <= 1'b0;
        end
    end
endmodule

module tlp_pack_x4 (
    input  wire         clk, rst_n,
    output wire         in_ready,
    input  wire         in_valid, in_sop, in_eop,
    input  wire [31:0]  in_data,
    input  wire [3:0]   in_parity,
    input  wire         out_ready,
    output reg          out_valid, out_sop, out_eop,
    output reg  [127:0] out_data,
    output reg  [15:0]  out_parity
);
    reg [1:0] lane;
    assign in_ready = !out_valid || out_ready;

    always @(posedge clk) begin
        if (!rst_n) begin
            out_valid <= 1'b0;
            lane <= 2'b0;
        end else if (in_valid && in_ready) begin
            case (lane)
                2'd0: begin
                    out_data <= {96'b0, in_data};
                    out_parity <= {12'b0, in_parity};
                    out_sop <= in_sop;
                end
                2'd1: begin
                    out_data[63:32] <= in_data;
                    out_parity[7:4] <= in_parity;
                end
                2'd2: begin
                    out_data[95:64] <= in_data;
                    out_parity[11:8] <= in_parity;
                end
                2'd3: begin
                    out_data[127:96] <= in_data;
                    out_parity[15:12] <= in_parity;
                end
            endcase
            out_eop <= in_eop;
            out_valid <= in_eop || lane == 2'd3;
            lane <= in_eop ? 2'b0 : lane + 1'b1;
        end else if (out_ready) begin
            out_valid <= 1'b0;
        end
    end
endmodule
