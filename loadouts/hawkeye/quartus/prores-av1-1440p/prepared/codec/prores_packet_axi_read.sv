// Bounded byte-addressed reads of one compressed frame in aligned AXI lines.
// Two adjacent cached lines cover every native 1-8-byte request.
module prores_packet_axi_read #(
    parameter logic [32:0] PACKET_BASE = 33'h102000000
) (
    input  logic clk, rst, begin_packet, active,
    input  logic [23:0] packet_bytes,
    output logic idle,
    input  logic req_valid,
    output logic req_ready,
    input  logic [23:0] req_offset,
    input  logic [3:0] req_bytes,
    output logic rsp_valid,
    input  logic rsp_ready,
    output logic [63:0] rsp_data,
    output logic rsp_error,
    output logic arvalid,
    input  logic arready,
    output logic [32:0] araddr,
    input  logic rvalid, rlast,
    output logic rready,
    input  logic [1:0] rresp,
    input  logic [6:0] rid,
    input  logic [255:0] rdata
);
    typedef enum logic [2:0] {IDLE, LOOKUP, ADDRESS, DATA, RESPONSE} state_t;
    state_t state;
    logic [1:0] cache_valid;
    logic [17:0] cache_tag [2];
    logic [255:0] cache_data [2];
    logic [18:0] line, lookup_line, next_line, fill_line;
    logic [4:0] lane, lookup_lane;
    logic [3:0] count, lookup_count;
    logic first_hit, next_hit, crosses, lookup, invalid_request;
    logic [511:0] pair;
    logic [63:0] data;

    assign idle = state == IDLE;
    assign req_ready = !rst && active && idle;
    assign rsp_valid = !rst && state == RESPONSE;
    assign arvalid = !rst && state == ADDRESS;
    assign araddr = PACKET_BASE + {9'd0,fill_line,5'd0};
    assign rready = !rst && state == DATA;
    assign invalid_request = req_bytes == 0 || req_bytes > 8 ||
                             {1'b0,req_offset} + {21'd0,req_bytes} > {1'b0,packet_bytes};
    assign lookup = state == LOOKUP || (req_valid && req_ready && !invalid_request);
    assign lookup_line = idle ? req_offset[23:5] : line;
    assign lookup_lane = idle ? req_offset[4:0] : lane;
    assign lookup_count = idle ? req_bytes : count;
    assign next_line = lookup_line + 1'b1;
    assign crosses = {1'b0,lookup_lane} + {2'b0,lookup_count} > 6'd32;
    assign first_hit = cache_valid[lookup_line[0]] && cache_tag[lookup_line[0]] == lookup_line[18:1];
    assign next_hit = cache_valid[next_line[0]] && cache_tag[next_line[0]] == next_line[18:1];
    assign pair = {cache_data[next_line[0]],cache_data[lookup_line[0]]};
    assign data = 64'(pair >> {lookup_lane,3'd0});

    always_ff @(posedge clk) begin
        if (rst || begin_packet) begin
            state <= IDLE;
            cache_valid <= 0;
        end else begin
            if (req_valid && req_ready) begin
                line <= req_offset[23:5];
                lane <= req_offset[4:0];
                count <= req_bytes;
            end
            if (lookup) begin
                if (!first_hit || (crosses && !next_hit)) begin
                    fill_line <= first_hit ? next_line : lookup_line;
                    state <= ADDRESS;
                end else begin
                    for (int i=0; i<8; i++) rsp_data[i*8+:8] <= i < int'(lookup_count) ? data[i*8+:8] : 8'd0;
                    rsp_error <= 0;
                    state <= RESPONSE;
                end
            end else case (state)
            IDLE: if (req_valid && req_ready && invalid_request) begin
                rsp_data <= 0;
                rsp_error <= 1;
                state <= RESPONSE;
            end
            ADDRESS: if (arready) begin
                rsp_error <= 0;
                state <= DATA;
            end
            DATA: if (rvalid) begin
                if (rresp != 0 || rid != 0) cache_valid[fill_line[0]] <= 0;
                if (rlast) begin
                    if (rresp != 0 || rid != 0 || rsp_error) begin
                        rsp_data <= 0;
                        rsp_error <= 1;
                        state <= RESPONSE;
                    end else begin
                        cache_valid[fill_line[0]] <= 1;
                        cache_tag[fill_line[0]] <= fill_line[18:1];
                        cache_data[fill_line[0]] <= rdata;
                        state <= LOOKUP;
                    end
                end else begin
                    // A single-beat AXI read requires RLAST on its first beat.
                    // Drain a malformed response to RLAST before returning.
                    rsp_error <= 1;
                end
            end
            RESPONSE: if (rsp_ready) state <= IDLE;
            default: state <= IDLE;
            endcase
        end
    end
endmodule
