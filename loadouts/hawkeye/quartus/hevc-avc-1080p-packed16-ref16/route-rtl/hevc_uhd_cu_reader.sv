// Read two adjacent coding units from a committed 3840x2160 I420 surface.
// Each output sample uses the four corresponding source samples and rounds
// by adding two before division. Padding replicates the last visible HD row.
module hevc_uhd_cu_reader #(
    parameter int READ_WINDOW = 24
) (
    input  logic clk, reset,
    input  logic cmd_valid,
    output logic cmd_ready,
    input  logic [32:0] luma_base, chroma_base,
    output logic arvalid,
    input  logic arready,
    output logic [32:0] araddr,
    input  logic rvalid,
    output logic rready,
    input  logic rlast,
    input  logic [1:0] rresp,
    input  logic [255:0] rdata,
    output logic sample_valid,
    input  logic sample_ready,
    output logic [7:0] sample_data,
    output logic sample_last,
    output logic done_valid,
    input  logic done_ready,
    output logic [21:0] done_bytes,
    output logic [7:0] done_status
);
    typedef enum logic [1:0] {IDLE, FETCH, EMIT, REPORT} state_t;
    state_t state;
    logic [32:0] saved_base, plane_base;
    logic [255:0] lines[96];
    logic [6:0] offered, retired, offered_next, retired_next;
    logic failed, address_held, issue, receive, retire, bad_reply;
    logic [5:0] column;
    logic [6:0] band, emit_top, emit_bottom;
    logic [8:0] sample_index;
    logic second_unit, chroma;
    logic [10:0] hd_row, visible_row;
    logic [11:0] uhd_row;
    logic [4:0] emit_lane;
    logic [255:0] top_row, bottom_row;
    logic [9:0] rounded_sum;

    initial if (READ_WINDOW < 1 || READ_WINDOW > 96)
        $error("READ_WINDOW must fit the 96-line UHD coding-unit pair");
    assign cmd_ready = !reset && state == IDLE;
    assign arvalid = !reset && state == FETCH && offered < 96 &&
                     (address_held || (!failed && offered - retired < 7'(READ_WINDOW)));
    assign rready = !reset && state == FETCH && retired < offered;
    assign issue = arvalid && arready;
    assign receive = rvalid && rready;
    assign retire = receive && rlast;
    assign bad_reply = receive && (!rlast || rresp != 0);
    assign offered_next = offered + 7'(issue);
    assign retired_next = retired + 7'(retire);
    assign sample_valid = !reset && state == EMIT;
    assign sample_last = sample_valid && band == 67 && column == 59 && second_unit && sample_index == 383;
    assign done_valid = !reset && state == REPORT;

    assign chroma = offered[6];
    assign hd_row = chroma ? {1'b0, band, offered[3:1]} : {band, offered[5:2]};
    assign visible_row = chroma ? (hd_row > 539 ? 11'd539 : hd_row) : (hd_row > 1079 ? 11'd1079 : hd_row);
    assign uhd_row = {visible_row, chroma ? offered[0] : offered[1]};
    assign plane_base = !chroma ? saved_base : saved_base + (offered[4] ? 33'd10368000 : 33'd8294400);
    assign araddr = chroma ? plane_base + 33'(uhd_row) * 33'd1920 + {22'd0, column, 5'd0} :
                             plane_base + 33'(uhd_row) * 33'd3840 + {21'd0, column, offered[0], 5'd0};

    // Luma uses two AXI lines per source row. Each chroma row uses one.
    assign emit_top = sample_index[8] ? {1'b1, 1'b0, sample_index[6], sample_index[5:3], 1'b0} :
                                       {1'b0, sample_index[7:4], 1'b0, second_unit};
    assign emit_bottom = emit_top + (sample_index[8] ? 7'd1 : 7'd2);
    assign emit_lane = sample_index[8] ? {second_unit, sample_index[2:0], 1'b0} :
                                        {sample_index[3:0], 1'b0};
    assign top_row = lines[emit_top];
    assign bottom_row = lines[emit_bottom];
    assign rounded_sum = 10'(top_row[{emit_lane, 3'd0}+:8]) + 10'(top_row[{emit_lane, 3'd0}+8+:8]) +
                         10'(bottom_row[{emit_lane, 3'd0}+:8]) + 10'(bottom_row[{emit_lane, 3'd0}+8+:8]) + 10'd2;
    assign sample_data = rounded_sum[9:2];

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            address_held <= 0;
        end else begin
            address_held <= arvalid && !arready;
            case (state)
                IDLE: if (cmd_valid) begin
                    saved_base <= luma_base;
                    column <= 0;
                    band <= 0;
                    offered <= 0;
                    retired <= 0;
                    done_bytes <= 0;
                    failed <= 0;
                    second_unit <= 0;
                    sample_index <= 0;
                    if (luma_base[4:0] == 0 && chroma_base == luma_base + 33'd8294400 &&
                        {1'b0, luma_base} + 34'd12441600 <= (34'd1 << 33)) begin
                        done_status <= 0;
                        state <= FETCH;
                    end else begin
                        done_status <= 1;
                        state <= REPORT;
                    end
                end
                FETCH: begin
                    offered <= offered_next;
                    retired <= retired_next;
                    if (bad_reply) begin
                        failed <= 1;
                        done_status <= 2;
                    end
                    if (retire && !failed && !bad_reply)
                        lines[retired] <= rdata;
                    if (failed || bad_reply) begin
                        if (offered_next == retired_next && !(arvalid && !arready))
                            state <= REPORT;
                    end else if (retired_next == 96)
                        state <= EMIT;
                end
                EMIT: if (sample_ready) begin
                    done_bytes <= done_bytes + 1'b1;
                    if (sample_index != 383)
                        sample_index <= sample_index + 1'b1;
                    else if (sample_last)
                        state <= REPORT;
                    else begin
                        sample_index <= 0;
                        second_unit <= !second_unit;
                        if (second_unit) begin
                            offered <= 0;
                            retired <= 0;
                            if (column == 59) begin
                                column <= 0;
                                band <= band + 1'b1;
                            end else
                                column <= column + 1'b1;
                            state <= FETCH;
                        end
                    end
                end
                REPORT: if (done_ready)
                    state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
