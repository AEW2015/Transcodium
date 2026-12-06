// Read a leased pitched HD NV12 surface as the Y/Cb/Cr raster expected by AV1.
// Cb and Cr are separate passes over UV, so no full chroma plane must be held.
module prores_hd_axi_reader (
    input logic clk, rst,
    input logic cmd_valid,
    output logic cmd_ready,
    input logic cmd_slot,
    input logic [31:0] cmd_lease,
    input logic [32:0] cmd_y, cmd_uv,
    input logic [31:0] cmd_pitch,
    output logic pixel_valid, pixel_last,
    input logic pixel_ready,
    output logic [7:0] pixel,
    output logic done_valid,
    input logic done_ready,
    output logic done_slot,
    output logic [31:0] done_lease,
    output logic [21:0] done_bytes,
    output logic [7:0] done_status,
    output logic arvalid,
    input logic arready,
    output logic [32:0] araddr,
    input logic rvalid, rlast,
    output logic rready,
    input logic [1:0] rresp,
    input logic [255:0] rdata
);
    localparam logic [32:0] HD0=33'h102800000, HD1=33'h102c00000, UV_OFFSET=33'h220000;
    localparam logic [32:0] PITCH=33'd2049;
    localparam logic [7:0] BAD_LEASE=8'hea, BAD_READ=8'heb;
    typedef enum logic [1:0] {IDLE, ACTIVE, DRAIN, REPORT} state_t;
    state_t state;
    logic [32:0] address, row_base, uv_base;
    logic [10:0] column, row;
    logic [1:0] plane, cache_valid;
    logic [26:0] cache_tag [2];
    logic [255:0] cache_data [2];
    logic [27:0] current_line, next_line, fetch_line;
    logic current_hit, next_hit, need_next, offer, outstanding, malformed;
    logic end_row, end_plane, pixel_fire, fault;
    logic [32:0] next_row;

    assign current_line = address[32:5];
    assign next_line = current_line + 1'b1;
    assign current_hit = cache_valid[current_line[0]] && cache_tag[current_line[0]] == current_line[27:1];
    assign next_hit = cache_valid[next_line[0]] && cache_tag[next_line[0]] == next_line[27:1];
    assign need_next = {next_line,5'd0} <= row_base + (plane == 1 ? 33'd1918 : 33'd1919);
    assign cmd_ready = !rst && state == IDLE;
    assign arvalid = !rst && offer;
    assign araddr = {fetch_line,5'd0};
    assign rready = !rst && outstanding;
    assign malformed = rvalid && rready && (rresp != 0 || !rlast);
    assign pixel_valid = !rst && state == ACTIVE && !fault && current_hit;
    assign pixel = cache_data[current_line[0]][{address[4:0],3'd0}+:8];
    assign pixel_fire = pixel_valid && pixel_ready;
    assign end_row = column == (plane == 0 ? 1919 : 959);
    assign end_plane = end_row && row == (plane == 0 ? 1079 : 539);
    assign pixel_last = plane == 2 && end_plane;
    assign next_row = row_base + PITCH;
    assign done_valid = !rst && state == REPORT;

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
            offer <= 0;
            outstanding <= 0;
            cache_valid <= 0;
            fault <= 0;
        end else begin
            if (arvalid && arready) begin
                offer <= 0;
                outstanding <= 1;
            end
            if (rvalid && rready && rlast) begin
                outstanding <= 0;
                if (!fault && !malformed) begin
                    cache_valid[fetch_line[0]] <= 1;
                    cache_tag[fetch_line[0]] <= fetch_line[27:1];
                    cache_data[fetch_line[0]] <= rdata;
                end
            end
            if (malformed) begin
                fault <= 1;
                done_status <= BAD_READ;
                state <= DRAIN;
            end
            case (state)
                IDLE: if (cmd_valid && cmd_ready) begin
                    done_slot <= cmd_slot;
                    done_lease <= cmd_lease;
                    done_bytes <= 0;
                    done_status <= 0;
                    fault <= 0;
                    cache_valid <= 0;
                    if (cmd_y != (cmd_slot ? HD1 : HD0) || cmd_uv != cmd_y + UV_OFFSET ||
                        cmd_pitch != 32'(PITCH) || cmd_lease == 0) begin
                        done_status <= BAD_LEASE;
                        state <= REPORT;
                    end else begin
                        address <= cmd_y;
                        row_base <= cmd_y;
                        uv_base <= cmd_uv;
                        column <= 0;
                        row <= 0;
                        plane <= 0;
                        state <= ACTIVE;
                    end
                end
                ACTIVE: if (!malformed) begin
                    if (!offer && !outstanding && !fault && (!current_hit || (need_next && !next_hit))) begin
                        fetch_line <= current_hit ? next_line : current_line;
                        offer <= 1;
                    end
                    if (pixel_fire) begin
                        done_bytes <= done_bytes + 1'b1;
                        if (pixel_last) state <= DRAIN;
                        else if (end_plane) begin
                            column <= 0;
                            row <= 0;
                            plane <= plane + 1'b1;
                            row_base <= uv_base;
                            address <= uv_base + (plane == 1 ? 33'd1 : 33'd0);
                        end else if (end_row) begin
                            column <= 0;
                            row <= row + 1'b1;
                            row_base <= next_row;
                            address <= next_row + (plane == 2 ? 33'd1 : 33'd0);
                        end else begin
                            column <= column + 1'b1;
                            address <= address + (plane == 0 ? 33'd1 : 33'd2);
                        end
                    end
                end
                DRAIN: if (!offer && !outstanding) state <= REPORT;
                REPORT: if (done_ready) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
