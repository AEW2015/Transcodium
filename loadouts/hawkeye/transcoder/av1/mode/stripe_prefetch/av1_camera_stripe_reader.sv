// Issue contiguous Y and UV stripe reads under one ordered Bank A requester.
module av1_camera_stripe_reader #(
    parameter logic [6:0] READ_ID = 7'd2
) (
    input logic clk, rst,
    input logic cmd_valid,
    output logic cmd_ready,
    input logic cmd_slot, cmd_bank,
    input logic [31:0] cmd_lease,
    input logic [4:0] cmd_stripe,
    input logic [32:0] cmd_y, cmd_uv,

    output logic line_valid,
    input logic line_ready,
    output logic line_bank, line_uv,
    output logic [5:0] line_row, line_column,
    output logic [255:0] line_data,

    output logic done_valid,
    input logic done_ready,
    output logic done_slot, done_bank,
    output logic [31:0] done_lease,
    output logic [4:0] done_stripe,
    output logic [1:0] done_status,

    output logic arvalid,
    input logic arready,
    output logic [32:0] araddr,
    output logic [7:0] arlen,
    output logic [6:0] arid,
    input logic rvalid,
    output logic rready,
    input logic [255:0] rdata,
    input logic [6:0] rid,
    input logic [1:0] rresp,
    input logic rlast
);
    localparam logic [1:0] OK = 2'd0, BAD_DESCRIPTOR = 2'd1, BAD_READ = 2'd2;
    typedef enum logic [1:0] {IDLE, FILL, DRAIN, REPORT} state_t;
    state_t state;
    logic offer, issue_uv, returned_uv;
    logic [27:0] request_line, uv_first_line;
    logic [12:0] issued, returned, total_lines, y_lines;
    logic [5:0] returned_row, returned_column, last_y_row;
    logic [4:0] outstanding;
    logic bad_descriptor, bad_beat, issue, read_fire, terminal, store;
    logic [33:0] y_end, uv_end;
    logic [27:0] y_offset_lines, uv_offset_lines;

    assign y_offset_lines = 28'(cmd_stripe) * 28'd3840;
    assign uv_offset_lines = 28'(cmd_stripe) * 28'd1920;
    assign y_end = {1'b0, cmd_y} + 34'd2073600;
    assign uv_end = {1'b0, cmd_uv} + 34'd1036800;
    assign bad_descriptor = cmd_stripe > 16 || cmd_lease == 0 || (|{cmd_y[4:0], cmd_uv[4:0]}) ||
                            y_end > (34'd1 << 33) || uv_end > (34'd1 << 33);
    assign cmd_ready = !rst && state == IDLE;
    assign done_valid = !rst && state == REPORT;
    assign arvalid = !rst && offer;
    assign araddr = {request_line, 5'd0};
    assign arlen = 0;
    assign arid = READ_ID;
    assign issue = arvalid && arready;
    assign bad_beat = rid != READ_ID || rresp != 0 || !rlast;
    assign rready = !rst && outstanding != 0 && (state == DRAIN || bad_beat || line_ready);
    assign read_fire = rvalid && rready;
    assign terminal = read_fire && rlast;
    assign line_valid = !rst && state == FILL && outstanding != 0 && rvalid && !bad_beat;
    assign store = line_valid && line_ready;
    assign line_bank = done_bank;
    assign line_uv = returned_uv;
    assign line_row = returned_row;
    assign line_column = returned_column;
    assign line_data = rdata;

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
            offer <= 1'b0;
            outstanding <= '0;
            issued <= '0;
            returned <= '0;
        end else begin
            if (cmd_valid && cmd_ready) begin
                done_slot <= cmd_slot;
                done_lease <= cmd_lease;
                done_bank <= cmd_bank;
                done_stripe <= cmd_stripe;
                done_status <= bad_descriptor ? BAD_DESCRIPTOR : OK;
                state <= bad_descriptor ? REPORT : FILL;
                request_line <= cmd_y[32:5] + y_offset_lines;
                uv_first_line <= cmd_uv[32:5] + uv_offset_lines;
                total_lines <= cmd_stripe == 16 ? 13'd5040 : 13'd5760;
                y_lines <= cmd_stripe == 16 ? 13'd3360 : 13'd3840;
                last_y_row <= cmd_stripe == 16 ? 6'd55 : 6'd63;
                issued <= '0;
                returned <= '0;
                issue_uv <= 1'b0;
                returned_uv <= 1'b0;
                returned_row <= '0;
                returned_column <= '0;
            end
            if (state == FILL && !offer && outstanding < 5'd16 && issued != total_lines &&
                !(read_fire && bad_beat))
                offer <= 1'b1;
            if (issue) begin
                offer <= 1'b0;
                issued <= issued + 1'b1;
                if (!issue_uv && issued + 1'b1 == y_lines) begin
                    issue_uv <= 1'b1;
                    request_line <= uv_first_line;
                end else begin
                    request_line <= request_line + 1'b1;
                end
            end
            case ({issue, terminal})
                2'b10: outstanding <= outstanding + 1'b1;
                2'b01: outstanding <= outstanding - 1'b1;
                default: begin end
            endcase
            if (store) begin
                returned <= returned + 1'b1;
                if (returned_column == 59) begin
                    returned_column <= '0;
                    if (!returned_uv && returned_row == last_y_row) begin
                        returned_uv <= 1'b1;
                        returned_row <= '0;
                    end else begin
                        returned_row <= returned_row + 1'b1;
                    end
                end else begin
                    returned_column <= returned_column + 1'b1;
                end
            end
            if (state == FILL && read_fire && bad_beat) begin
                done_status <= BAD_READ;
                state <= DRAIN;
            end else if (state == FILL && store && returned + 1'b1 == total_lines) begin
                state <= REPORT;
            end else if (state == DRAIN && outstanding == 0 && !offer) begin
                state <= REPORT;
            end else if (done_valid && done_ready) begin
                state <= IDLE;
            end
        end
    end
endmodule
