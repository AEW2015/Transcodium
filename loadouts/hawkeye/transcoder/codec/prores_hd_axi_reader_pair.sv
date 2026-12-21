// Read the leased 1080p NV12 surface as planar Y, Cb and Cr pairs for AV1.
// Each AXI response carries 32 bytes. Reserve one FIFO slot per accepted AR.
module prores_hd_axi_reader_pair (
    input  logic         clk, rst,
    input  logic         cmd_valid,
    output logic         cmd_ready,
    input  logic         cmd_slot,
    input  logic  [31:0] cmd_lease,
    input  logic  [32:0] cmd_y, cmd_uv,
    input  logic  [31:0] cmd_pitch,
    output logic         pixel_valid, pixel_last,
    input  logic         pixel_ready,
    output logic  [15:0] pixel,
    output logic         done_valid,
    input  logic         done_ready,
    output logic         done_slot,
    output logic  [31:0] done_lease,
    output logic  [21:0] done_bytes,
    output logic   [7:0] done_status,
    output logic         arvalid,
    input  logic         arready,
    output logic  [32:0] araddr,
    input  logic         rvalid, rlast,
    output logic         rready,
    input  logic   [1:0] rresp,
    input  logic [255:0] rdata
);
    localparam logic [32:0] HD0 = 33'h102800000, HD1 = 33'h102c00000;
    localparam logic [32:0] UV_OFFSET = 33'd2073600, UV_BYTES = 33'd1036800;
    localparam logic [31:0] PITCH = 32'd1920;
    localparam logic [7:0] BAD_LEASE = 8'hea, BAD_READ = 8'heb;
    typedef enum logic [1:0] {IDLE, ACTIVE, DRAIN, REPORT} state_t;
    state_t state;

    logic [32:0] address, uv_base;
    logic [27:0] request_line, final_line;
    logic [19:0] pairs_remaining;
    logic [1:0] plane;
    logic [255:0] line_data [8];
    logic [2:0] line_head, line_tail;
    logic [3:0] outstanding, buffered;
    logic [4:0] reserved, second_sample;
    logic offer, malformed, issue, reply, store_line, retire_line;
    logic end_plane, pixel_fire, fault, end_line;
    logic [32:0] end_uv_address;

    assign reserved = {1'b0, outstanding} + {1'b0, buffered};
    assign cmd_ready = !rst && state == IDLE;
    assign arvalid = !rst && offer;
    assign araddr = {request_line, 5'd0};
    assign rready = !rst && outstanding != 0;
    assign issue = arvalid && arready;
    assign reply = rvalid && rready && rlast;
    assign malformed = rvalid && rready && (rresp != 0 || !rlast);
    assign store_line = reply && !malformed && !fault;
    assign pixel_valid = !rst && state == ACTIVE && !fault && !malformed && buffered != 0;
    assign second_sample = address[4:0] + (plane == 0 ? 5'd1 : 5'd2);
    assign pixel[7:0] = line_data[line_head][{address[4:0], 3'd0} +: 8];
    assign pixel[15:8] = line_data[line_head][{second_sample, 3'd0} +: 8];
    assign pixel_fire = pixel_valid && pixel_ready;
    assign end_line = plane == 0 ? address[4:1] == 4'd15 : address[4:2] == 3'd7;
    assign retire_line = pixel_fire && end_line;
    assign end_plane = pairs_remaining == 1;
    assign pixel_last = plane == 2 && end_plane;
    assign end_uv_address = uv_base + UV_BYTES - 1'b1;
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
            case ({issue, reply})
                2'b10: outstanding <= outstanding + 1'b1;
                2'b01: outstanding <= outstanding - 1'b1;
                default: ;
            endcase
            case ({store_line, retire_line})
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
                        cmd_pitch != PITCH || cmd_lease == 0) begin
                        done_status <= BAD_LEASE;
                        state <= REPORT;
                    end else begin
                        address <= cmd_y;
                        uv_base <= cmd_uv;
                        request_line <= cmd_y[32:5];
                        final_line <= cmd_uv[32:5] - 1'b1;
                        pairs_remaining <= 20'd1036800;
                        plane <= 0;
                        state <= ACTIVE;
                    end
                end
                ACTIVE: if (!malformed) begin
                    if (!offer && !fault && reserved < 8 && request_line <= final_line) offer <= 1;
                    if (pixel_fire) begin
                        done_bytes <= done_bytes + 22'd2;
                        if (pixel_last) state <= DRAIN;
                        else if (end_plane) begin
                            // The previous plane retired its final line before switching to UV.
                            address <= uv_base + (plane == 1 ? 33'd1 : 33'd0);
                            request_line <= uv_base[32:5];
                            final_line <= end_uv_address[32:5];
                            pairs_remaining <= 20'd259200;
                            plane <= plane + 1'b1;
                        end else begin
                            address <= address + (plane == 0 ? 33'd2 : 33'd4);
                            pairs_remaining <= pairs_remaining - 1'b1;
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
