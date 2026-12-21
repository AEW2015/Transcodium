// Eight direct-mapped tagged lines for the current compressed ProRes packet.
// One outstanding AXI read can fill up to six adjacent 32-byte lines.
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
    output logic [7:0] arlen,
    input  logic rvalid, rlast,
    output logic rready,
    input  logic [1:0] rresp,
    input  logic [6:0] rid,
    input  logic [255:0] rdata
);
    initial begin
        if (PACKET_BASE[4:0] != 0) $error("Compressed packet base must be 32-byte aligned");
    end

    typedef enum logic [2:0] {IDLE, LOOKUP, ADDRESS, DATA, RESPONSE} state_t;
    typedef logic [18:0] line_t;
    state_t state;
    logic [7:0] cache_valid, tentative, fill_bit;
    logic [15:0] cache_tag [8];
    logic [255:0] cache_data [8];
    line_t line, lookup_line, next_line, fill_line, miss_line;
    logic [4:0] lane, lookup_lane;
    logic [3:0] count, lookup_count;
    logic first_hit, next_hit, crosses, lookup, invalid_request;
    logic preserve_first, preserve_next;
    logic [6:0] page_line;
    logic [24:0] miss_byte, extent;
    logic [2:0] offer_len, refill_len;
    logic [3:0] remaining;
    logic bad_reply;
    logic [511:0] pair;
    logic [63:0] data;

    assign idle = state == IDLE;
    assign req_ready = !rst && !begin_packet && active && idle;
    assign rsp_valid = !rst && state == RESPONSE;
    assign arvalid = !rst && state == ADDRESS;
    assign araddr = PACKET_BASE + {9'd0,fill_line,5'd0};
    assign arlen = {5'd0,offer_len};
    assign rready = !rst && state == DATA;
    assign invalid_request = req_bytes == 0 || req_bytes > 8 ||
                             {1'b0,req_offset} + {21'd0,req_bytes} > {1'b0,packet_bytes};
    assign lookup = state == LOOKUP || (req_valid && req_ready && !invalid_request);
    assign lookup_line = idle ? req_offset[23:5] : line;
    assign lookup_lane = idle ? req_offset[4:0] : lane;
    assign lookup_count = idle ? req_bytes : count;
    assign next_line = lookup_line + 1'b1;
    assign crosses = {1'b0,lookup_lane} + {2'd0,lookup_count} > 6'd32;
    assign first_hit = cache_valid[lookup_line[2:0]] && cache_tag[lookup_line[2:0]] == lookup_line[18:3];
    assign next_hit = cache_valid[next_line[2:0]] && cache_tag[next_line[2:0]] == next_line[18:3];
    assign pair = {cache_data[next_line[2:0]],cache_data[lookup_line[2:0]]};
    assign data = 64'(pair >> {lookup_lane,3'd0});

    // Only an aligned tail line may contain bytes beyond the logical extent.
    // Every offered beat starts before that extent and stays on its AXI page.
    assign miss_line = first_hit ? next_line : lookup_line;
    assign miss_byte = {1'b0,miss_line,5'd0};
    assign extent = {1'b0,packet_bytes};
    assign page_line = PACKET_BASE[11:5] + miss_line[6:0];
    // A full-cache refill from the missing second line would evict its
    // already-resident first half. A cached second half needs no refill.
    assign preserve_first = crosses && first_hit;
    assign preserve_next = crosses && !first_hit && next_hit;
    always_comb begin
        refill_len = 0;
        for (int beat=1; beat<6; beat++) begin
            if (!preserve_next && (beat != 7 || !preserve_first) &&
                {1'b0,page_line} + 8'(beat) < 8'd128 &&
                miss_byte + 25'(32*beat) < extent)
                refill_len = 3'(beat);
        end
    end
    assign fill_bit = 8'b00000001 << fill_line[2:0];
    assign bad_reply = rresp != 0 || rid != 0 || rlast != (remaining == 4'd1);

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
            cache_valid <= 0;
        end else if (begin_packet && idle) begin
            cache_valid <= 0;
        end else begin
            if (req_valid && req_ready) begin
                line <= req_offset[23:5];
                lane <= req_offset[4:0];
                count <= req_bytes;
            end
            if (lookup) begin
                if (!first_hit || (crosses && !next_hit)) begin
                    fill_line <= miss_line;
                    offer_len <= refill_len;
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
                    tentative <= 0;
                    remaining <= {1'b0,offer_len} + 4'd1;
                    state <= DATA;
                end
                DATA: if (rvalid) begin
                    if (bad_reply || rsp_error) begin
                        rsp_error <= 1;
                    end else begin
                        cache_data[fill_line[2:0]] <= rdata;
                        cache_tag[fill_line[2:0]] <= fill_line[18:3];
                        tentative <= tentative | fill_bit;
                        cache_valid <= rlast ? cache_valid | tentative | fill_bit : cache_valid & ~fill_bit;
                    end
                    if (rlast) begin
                        if (bad_reply || rsp_error) begin
                            rsp_data <= 0;
                            state <= RESPONSE;
                        end else state <= LOOKUP;
                    end else begin
                        if (remaining != 0) remaining <= remaining - 1'b1;
                        if (remaining > 1) fill_line <= fill_line + 1'b1;
                    end
                end
                RESPONSE: if (rsp_ready) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
