// The scaler writer submits each aligned surface line once. Its single AXI
// write ID returns responses in issue order. Publish a stripe only when the
// last line for both planes has received a successful B response.
module prores_nv12_stripe_fences (
    input logic clk, rst, launch,
    input logic issue,
    input logic [16:0] issue_line,
    input logic response, response_error, abort_frame,
    output logic [16:0] ready,
    output logic fault
);
    localparam int LUMA_LINES = 1080 * 60;
    localparam int CREDITS = 8;

    logic [16:0] stripe_by_line, response_stripe, completed;
    logic [16:0] issue_order[CREDITS];
    logic [2:0] write_index, read_index;
    logic [3:0] pending;
    logic retire, enqueue, protocol_error, failed, fault_latched;

    assign retire = response && pending != 0;
    assign enqueue = issue && (pending < CREDITS || retire) && |stripe_by_line;
    assign protocol_error = (issue && !enqueue) || (response && !retire) ||
                            (retire && |(response_stripe & completed));
    assign failed = abort_frame || protocol_error || (response && response_error);
    assign fault = fault_latched || failed;
    assign ready = (rst || launch || fault) ? '0 : completed;
    assign response_stripe = issue_order[read_index];

    always_ff @(posedge clk) begin
        if (rst || launch) begin
            write_index <= '0;
            read_index <= '0;
            pending <= '0;
            fault_latched <= !rst && pending != 0;
        end else begin
            if (enqueue) begin
                issue_order[write_index] <= stripe_by_line;
                write_index <= write_index + 1'b1;
            end
            if (retire) read_index <= read_index + 1'b1;
            case ({enqueue, retire})
                2'b10: pending <= pending + 1'b1;
                2'b01: pending <= pending - 1'b1;
                default: ;
            endcase
            if (failed) fault_latched <= 1'b1;
        end
    end

    for (genvar index = 0; index < 17; index++) begin : stripes
        localparam int Y_FIRST = index * 64 * 60;
        localparam int Y_END = index == 16 ? LUMA_LINES : (index + 1) * 64 * 60;
        localparam int UV_FIRST = LUMA_LINES + index * 32 * 60;
        localparam int UV_END = LUMA_LINES + (index == 16 ? 540 : (index + 1) * 32) * 60;
        localparam int LINES = Y_END - Y_FIRST + UV_END - UV_FIRST;
        logic [12:0] remaining;

        assign stripe_by_line[index] = (issue_line >= 17'(Y_FIRST) && issue_line < 17'(Y_END)) ||
                                       (issue_line >= 17'(UV_FIRST) && issue_line < 17'(UV_END));
        assign completed[index] = remaining == 0;

        always_ff @(posedge clk) begin
            if (rst || launch) remaining <= 13'(LINES);
            else if (retire && !fault && response_stripe[index] && !completed[index])
                remaining <= remaining - 1'b1;
        end
    end
endmodule
