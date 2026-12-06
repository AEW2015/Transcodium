`timescale 1ns/1ps
// PCIE4CE 256-bit, DWORD-aligned, nonstraddled completer for the queued BAR.
// A soft quiesce stops new requests and preserves accepted work through CC.
module queued_codec_cq_cc #(
    parameter int BAR_APERTURE_LOG2 = 17
) (
    input logic clk, reset, quiesce,
    output logic completer_idle,
    input logic [255:0] cq_data,
    input logic [87:0] cq_user,
    input logic [7:0] cq_keep,
    input logic cq_valid, cq_last,
    output logic cq_ready,
    output logic [255:0] cc_data,
    output logic [32:0] cc_user,
    output logic [7:0] cc_keep,
    output logic cc_valid, cc_last,
    input logic cc_ready,

    output logic mmio_valid, mmio_write,
    input logic mmio_ready,
    output logic [11:0] mmio_address,
    output logic [31:0] mmio_write_data,
    output logic [3:0] mmio_write_keep,
    input logic mmio_read_valid,
    output logic mmio_read_ready,
    input logic [31:0] mmio_read_data
);
    typedef enum logic [2:0] {LISTEN, MMIO, READ_REPLY, DISCARD_TAIL, CC_REPLY} state_t;
    state_t state;
    logic return_unsupported;

    wire [3:0] request_type = cq_data[78:75];
    wire posted_write = request_type == 1;
    wire memory_read = request_type == 0;
    wire nonposted = memory_read || (request_type >= 2 && request_type <= 7);
    localparam logic [63:0] UPPER_BAR_OFFSET = ((64'd1 << BAR_APERTURE_LOG2) - 1) & ~64'hfff;
    wire one_word = cq_user[40] && cq_last && !cq_user[41] && cq_data[114:104] == 0 &&
                    (cq_data[63:0] & UPPER_BAR_OFFSET) == 0 && cq_data[1:0] == 0 &&
                    cq_data[74:64] == 11'd1 && cq_user[7:4] == 0;
    wire valid_write = one_word && posted_write && cq_keep == 8'h1f && cq_user[3:0] == 4'hf;
    wire read_word = one_word && memory_read && cq_keep == 8'h0f;
    wire [31:0] unsupported_sideband = {8'd0,cq_user[52:45],5'd0,cq_user[44:42],cq_user[7:0]};

    function automatic logic [95:0] cc_header(input logic [127:0] request,
                                              input logic [3:0] first_be,
                                              input bit unsupported);
        logic [95:0] report;
        logic [3:0] kind;
        logic [1:0] first_lane;
        report = 0;
        kind = request[78:75];
        first_lane = first_be[0] ? 0 : first_be[1] ? 1 : first_be[2] ? 2 : first_be[3] ? 3 : 0;
        if (kind == 0) report[6:0] = {request[6:2],first_lane};
        if (kind == 0 || kind >= 4) report[9:8] = request[1:0];
        if (kind == 2 || kind == 3) report[28:16] = 13'd4;
        else if (!unsupported) report[28:16] = first_be == 0 ? 13'd1 : 13'd4;
        report[29] = kind == 7;
        report[31] = request[79]; // Tag[8]
        report[42:32] = unsupported ? 11'd0 : 11'd1;
        report[45:43] = unsupported ? 3'd1 : 3'd0;
        report[47] = request[127]; // Tag[9]
        report[63:48] = request[95:80];
        report[71:64] = request[103:96];
        report[79:72] = request[111:104];
        report[91:89] = request[123:121];
        report[94:92] = request[126:124];
        return report;
    endfunction

    assign completer_idle = !reset && state == LISTEN;
    assign cq_ready = !reset && ((state == LISTEN && !quiesce) || state == DISCARD_TAIL);
    assign cc_valid = !reset && state == CC_REPLY;
    assign cc_user = 0;
    assign cc_last = 1;
    assign mmio_valid = !reset && state == MMIO;
    assign mmio_read_ready = !reset && state == READ_REPLY;

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= LISTEN;
            return_unsupported <= 0;
        end else begin
            case (state)
                LISTEN: if (cq_valid && cq_ready) begin
                    if (valid_write || (read_word && cq_user[3:0] == 4'hf)) begin
                        mmio_write <= posted_write;
                        mmio_address <= {cq_data[11:2],2'b00};
                        mmio_write_data <= cq_data[159:128];
                        mmio_write_keep <= cq_user[3:0];
                        cc_data <= {160'd0, cc_header(cq_data[127:0],cq_user[3:0],1'b0)};
                        cc_keep <= 8'h0f;
                        state <= MMIO;
                    end else if (read_word && cq_user[3:0] == 0) begin
                        // PCIe zero-length read is a fence, with a dummy DWORD.
                        cc_data <= {160'd0, cc_header(cq_data[127:0],4'd0,1'b0)};
                        cc_keep <= 8'h0f;
                        state <= CC_REPLY;
                    end else begin
                        return_unsupported <= nonposted && cq_user[40];
                        if (nonposted && cq_user[40]) begin
                            // PG213 error reports carry the original request
                            // and sideband after the three-DWORD CC header.
                            cc_data <= {cq_data[127:0],unsupported_sideband,
                                        cc_header(cq_data[127:0],cq_user[3:0],1'b1)};
                            cc_keep <= 8'hff;
                        end
                        if (!cq_last) state <= DISCARD_TAIL;
                        else if (nonposted && cq_user[40] && !cq_user[41]) state <= CC_REPLY;
                    end
                end
                MMIO: if (mmio_ready) state <= mmio_write ? LISTEN : READ_REPLY;
                READ_REPLY: if (mmio_read_valid) begin
                    cc_data[127:96] <= mmio_read_data;
                    state <= CC_REPLY;
                end
                DISCARD_TAIL: if (cq_valid && cq_last)
                    state <= return_unsupported && !cq_user[41] ? CC_REPLY : LISTEN;
                CC_REPLY: if (cc_ready) state <= LISTEN;
                default: state <= LISTEN;
            endcase
        end
    end
endmodule
