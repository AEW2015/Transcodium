// AXI IDs 0/1 belong to the HEVC frontend. AV1 uses AR ID 2 and AW ID 3.
// A stalled AR keeps its owner. AW and W hold one owner until both fire.
module geometry_axi_arbiter (
    input logic clk, rst,
    input bank2b_axi::request_t decode, encode,
    output bank2b_axi::response_t decode_response, encode_response,
    output bank2b_axi::request_t memory,
    input bank2b_axi::response_t memory_response
);
    import bank2b_axi::*;
    logic read_locked, read_owner, prefer_encode_read;
    logic write_locked, write_owner, prefer_encode_write;
    logic aw_sent, w_sent;
    logic read_encode, write_encode;
    request_t read_request, write_request;

    wire decode_write = decode.aw.valid || decode.wvalid;
    wire encode_write = encode.aw.valid || encode.wvalid;
    assign read_encode = read_locked ? read_owner : encode.ar.valid && (!decode.ar.valid || prefer_encode_read);
    assign write_encode = write_locked ? write_owner : encode_write && (!decode_write || prefer_encode_write);
    assign read_request = read_encode ? encode : decode;
    assign write_request = write_encode ? encode : decode;

    wire aw_fire = memory.aw.valid && memory_response.awready;
    wire w_fire = memory.wvalid && memory_response.wready;
    wire write_finish = (aw_sent || aw_fire) && (w_sent || w_fire);
    wire route_r = memory_response.rid == 2;
    wire route_b = memory_response.bid == 3;

    always_comb begin
        memory = write_request;
        memory.ar = read_request.ar;
        memory.aw.valid = write_request.aw.valid && !aw_sent;
        memory.wvalid = write_request.wvalid && !w_sent;
        memory.rready = route_r ? encode.rready : decode.rready;
        memory.bready = route_b ? encode.bready : decode.bready;
        decode_response = memory_response;
        decode_response.arready = memory_response.arready && !read_encode;
        decode_response.awready = memory_response.awready && !write_encode && !aw_sent;
        decode_response.wready = memory_response.wready && !write_encode && !w_sent;
        decode_response.rvalid = memory_response.rvalid && !route_r;
        decode_response.bvalid = memory_response.bvalid && !route_b;
        encode_response = memory_response;
        encode_response.arready = memory_response.arready && read_encode;
        encode_response.awready = memory_response.awready && write_encode && !aw_sent;
        encode_response.wready = memory_response.wready && write_encode && !w_sent;
        encode_response.rvalid = memory_response.rvalid && route_r;
        encode_response.bvalid = memory_response.bvalid && route_b;
        if (rst) begin
            memory = '0;
            decode_response = '0;
            encode_response = '0;
        end
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            read_locked <= 0;
            read_owner <= 0;
            prefer_encode_read <= 0;
            write_locked <= 0;
            write_owner <= 0;
            prefer_encode_write <= 0;
            aw_sent <= 0;
            w_sent <= 0;
        end else begin
            if (memory.ar.valid) begin
                read_locked <= !memory_response.arready;
                read_owner <= read_encode;
                if (memory_response.arready)
                    prefer_encode_read <= !read_encode;
            end
            if (write_finish) begin
                write_locked <= 0;
                aw_sent <= 0;
                w_sent <= 0;
                prefer_encode_write <= !write_encode;
            end else if (memory.aw.valid || memory.wvalid) begin
                write_locked <= 1;
                write_owner <= write_encode;
                aw_sent <= aw_sent || aw_fire;
                w_sent <= w_sent || w_fire;
            end
        end
    end
endmodule
