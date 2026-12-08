// Read a leased pitched HD NV12 surface as the Y/Cb/Cr raster expected by AV1.
// The chroma pass carries all sixteen Cb/Cr pairs together. Prefetch across tightly packed rows
// with up to 32 aligned lines requested or buffered.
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
    output logic [255:0] pixel,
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
    localparam logic [32:0] HD0=33'h102800000, HD1=33'h102c00000, UV_OFFSET=33'd2073600;
    localparam logic [32:0] PITCH=33'd1920;
    localparam logic [32:0] UV_BYTES=33'd1036800;
    localparam int LINE_DEPTH=32;
    localparam int LINE_INDEX_BITS=$clog2(LINE_DEPTH);
    localparam logic [7:0] BAD_LEASE=8'hea, BAD_READ=8'heb;
    typedef enum logic [1:0] {IDLE, ACTIVE, DRAIN, REPORT} state_t;
    state_t state;
    logic [32:0] address, row_base, uv_base;
    logic [10:0] column, row;
    logic [1:0] plane;
    logic [255:0] line_data [LINE_DEPTH];
    logic [LINE_INDEX_BITS-1:0] line_head, line_tail;
    logic [LINE_INDEX_BITS:0] outstanding, buffered;
    logic [LINE_INDEX_BITS+1:0] reserved;
    logic [27:0] request_line;
    logic offer, malformed, issue, reply, store_line, retire_line;
    logic end_row, end_plane, pixel_fire, fault, end_line;
    logic [32:0] next_row, next_row_sample, plane_last_line;

    assign plane_last_line = (plane == 0 ? uv_base : uv_base + UV_BYTES) - 33'd32;
    assign reserved = {1'b0,outstanding} + {1'b0,buffered};
    assign cmd_ready = !rst && state == IDLE;
    assign arvalid = !rst && offer;
    assign araddr = {request_line,5'd0};
    assign rready = !rst && outstanding != 0;
    assign issue = arvalid && arready;
    assign reply = rvalid && rready && rlast;
    assign malformed = rvalid && rready && (rresp != 0 || !rlast);
    assign store_line = reply && !malformed && !fault;
    assign pixel_valid = !rst && state == ACTIVE && !fault && !malformed && buffered != 0;
    wire [255:0] head_line = line_data[line_head];
    wire [127:0] luma_samples = address[4] ? head_line[255:128] : head_line[127:0];
    for (genvar sample = 0; sample < 16; sample++) begin : group_samples
        assign pixel[sample*8+:8] = plane == 0 ? luma_samples[sample*8+:8] :
                   head_line[(2*sample)*8+:8];
        assign pixel[128 + sample*8 +: 8] = plane == 0 ? 8'd0 : head_line[(2*sample+1)*8+:8];
    end
    assign pixel_fire = pixel_valid && pixel_ready;
    assign end_row = column == (plane == 0 ? 1904 : 944);
    assign end_plane = end_row && row == (plane == 0 ? 1079 : 539);
    // Luma takes half a native line. Sixteen chroma sites take the whole line.
    assign end_line = plane != 0 || address[4];
    assign retire_line = pixel_fire && (end_row || end_line);
    assign pixel_last = plane == 1 && end_plane;
    assign next_row = row_base + PITCH;
    assign next_row_sample = next_row + (plane == 2 ? 33'd1 : 33'd0);
    assign done_valid = !rst && state == REPORT;

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
            offer <= 0;
            outstanding <= 0;
            buffered <= 0;
            line_head <= 0;
            line_tail <= 0;
            fault <= 0;
        end else begin
            if (issue) begin
                offer <= 0;
                request_line <= request_line + 1'b1;
            end
            case ({issue,reply})
                2'b10: outstanding <= outstanding + 1'b1;
                2'b01: outstanding <= outstanding - 1'b1;
                default: ;
            endcase
            case ({store_line,retire_line})
                2'b10: buffered <= buffered + 1'b1;
                2'b01: buffered <= buffered - 1'b1;
                default: ;
            endcase
            if (store_line) begin
                line_data[line_tail] <= rdata;
                line_tail <= line_tail + 1'b1;
            end
            if (retire_line) line_head <= line_head + 1'b1;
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
                    buffered <= 0;
                    line_head <= 0;
                    line_tail <= 0;
                    if (cmd_y != (cmd_slot ? HD1 : HD0) || cmd_uv != cmd_y + UV_OFFSET ||
                        cmd_pitch != 32'(PITCH) || cmd_lease == 0) begin
                        done_status <= BAD_LEASE;
                        state <= REPORT;
                    end else begin
                        address <= cmd_y;
                        request_line <= cmd_y[32:5];
                        row_base <= cmd_y;
                        uv_base <= cmd_uv;
                        column <= 0;
                        row <= 0;
                        plane <= 0;
                        state <= ACTIVE;
                    end
                end
                ACTIVE: if (!malformed) begin
                    if (!offer && !fault && reserved < (LINE_INDEX_BITS+2)'(LINE_DEPTH) && outstanding < (LINE_INDEX_BITS+1)'(16) &&
                            request_line <= plane_last_line[32:5]) begin
                        offer <= 1;
                    end
                    if (pixel_fire) begin
                        done_bytes <= done_bytes + (plane == 0 ? 22'd16 : 22'd32);
                        if (pixel_last) state <= DRAIN;
                        else if (end_plane) begin
                            column <= 0;
                            row <= 0;
                            plane <= plane + 1'b1;
                            row_base <= uv_base;
                            address <= uv_base + (plane == 1 ? 33'd1 : 33'd0);
                            request_line <= uv_base[32:5];
                        end else if (end_row) begin
                            column <= 0;
                            row <= row + 1'b1;
                            row_base <= next_row;
                            address <= next_row_sample;
                        end else begin
                            column <= column + 11'd16;
                            address <= address + (plane == 0 ? 33'd16 : 33'd32);
                        end
                    end
                end
                DRAIN: if (!offer && outstanding == 0) state <= REPORT;
                REPORT: if (done_ready) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
