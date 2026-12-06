package prores_memory_port;
    typedef struct packed {
        logic arvalid, rready, awvalid, wvalid, bready;
        logic [32:0] araddr, awaddr;
        logic [255:0] wdata;
        logic [31:0] wstrb;
    } request_t;
    typedef struct packed {
        logic arready, rvalid, rlast, awready, wready, bvalid;
        logic [1:0] rresp, bresp;
        logic [255:0] rdata;
    } response_t;
endpackage

// DDR-clock arbitration. ID 0 belongs to the decoder and ID 1 to the scaler.
// A write grant holds until its own AW and W have both been accepted. Per-ID
// response credits allow DDR to reorder across clients, never within one ID.
module prores_memory_arbiter (
    input logic clk, rst,
    input prores_memory_port::request_t decoder, scaler,
    output prores_memory_port::response_t decoder_response, scaler_response,
    output logic fault,
    output logic awvalid, wvalid, bready,
    input logic awready, wready, bvalid,
    output logic [32:0] awaddr,
    output logic [6:0] awid,
    output logic [255:0] wdata,
    output logic [31:0] wstrb,
    input logic [1:0] bresp,
    input logic [6:0] bid,
    output logic arvalid, rready,
    input logic arready, rvalid, rlast,
    output logic [32:0] araddr,
    output logic [6:0] arid,
    input logic [1:0] rresp,
    input logic [6:0] rid,
    input logic [255:0] rdata
);
    import prores_memory_port::*;
    // Preserve the launch register of the asynchronous fault synchronizer.
    (* preserve, dont_merge, dont_retime *) logic fault_latched;
    assign fault = fault_latched;
    logic read_locked, read_grant, read_priority;
    logic write_locked, write_grant, write_priority, aw_sent, w_sent;
    logic [1:0] read_count [2];
    logic [3:0] write_count [2];
    logic read_owner, write_owner, read0, read1, write0, write1;
    logic read_allowed, write_allowed, take_read, take_write, take_r, take_b, legal_r, legal_b;
    request_t read_request, write_request;

    assign read0 = decoder.arvalid && read_count[0] < 1;
    assign read1 = scaler.arvalid && read_count[1] < 2;
    assign write0 = (decoder.awvalid || decoder.wvalid) && write_count[0] < 8;
    assign write1 = (scaler.awvalid || scaler.wvalid) && write_count[1] < 1;
    assign read_owner = read_locked ? read_grant : (read1 && (!read0 || read_priority));
    assign write_owner = write_locked ? write_grant : (write1 && (!write0 || write_priority));
    assign read_request = read_owner ? scaler : decoder;
    assign write_request = write_owner ? scaler : decoder;
    assign read_allowed = !rst && (read_locked || (!fault_latched && (read0 || read1)));
    assign write_allowed = !rst && (write_locked || (!fault_latched && (write0 || write1)));

    assign arvalid = read_allowed && read_request.arvalid;
    assign araddr = read_request.araddr;
    assign arid = {6'd0,read_owner};
    assign take_read = arvalid && arready;
    assign awvalid = write_allowed && write_request.awvalid && !aw_sent;
    assign awaddr = write_request.awaddr;
    assign awid = {6'd0,write_owner};
    assign wvalid = write_allowed && write_request.wvalid && !w_sent;
    assign wdata = write_request.wdata;
    assign wstrb = write_request.wstrb;
    assign take_write = (aw_sent || (awvalid && awready)) && (w_sent || (wvalid && wready));
    assign legal_r = rid[6:1] == 0 && read_count[rid[0]] != 0;
    assign legal_b = bid[6:1] == 0 && write_count[bid[0]] != 0;
    assign rready = !rst && legal_r && (rid[0] ? scaler.rready : decoder.rready);
    assign bready = !rst && legal_b && (bid[0] ? scaler.bready : decoder.bready);
    assign take_r = rvalid && rready && rlast;
    assign take_b = bvalid && bready;

    assign decoder_response = {
        read_allowed && !read_owner && arready, !rst && rvalid && legal_r && !rid[0], rlast,
        write_allowed && !write_owner && !aw_sent && awready,
        write_allowed && !write_owner && !w_sent && wready, !rst && bvalid && legal_b && !bid[0],
        rresp,bresp,rdata
    };
    assign scaler_response = {
        read_allowed && read_owner && arready, !rst && rvalid && legal_r && rid[0], rlast,
        write_allowed && write_owner && !aw_sent && awready,
        write_allowed && write_owner && !w_sent && wready, !rst && bvalid && legal_b && bid[0],
        rresp,bresp,rdata
    };

    always_ff @(posedge clk) begin
        if (rst) begin
            fault_latched <= 0;
            read_locked <= 0;
            write_locked <= 0;
            read_priority <= 0;
            write_priority <= 0;
            aw_sent <= 0;
            w_sent <= 0;
            read_count[0] <= 0;
            read_count[1] <= 0;
            write_count[0] <= 0;
            write_count[1] <= 0;
        end else begin
            if ((rvalid && !legal_r) || (bvalid && !legal_b)) fault_latched <= 1;
            if (take_read) begin
                read_locked <= 0;
                read_priority <= !read_owner;
            end else if (arvalid) begin
                read_locked <= 1;
                read_grant <= read_owner;
            end
            if (take_write) begin
                write_locked <= 0;
                write_priority <= !write_owner;
                aw_sent <= 0;
                w_sent <= 0;
            end else if (awvalid || wvalid) begin
                write_locked <= 1;
                write_grant <= write_owner;
                if (awvalid && awready) aw_sent <= 1;
                if (wvalid && wready) w_sent <= 1;
            end
            for (int owner=0; owner<2; owner++) begin
                case ({take_read && read_owner == 1'(owner), take_r && rid[0] == 1'(owner)})
                    2'b10: read_count[owner] <= read_count[owner] + 1'b1;
                    2'b01: read_count[owner] <= read_count[owner] - 1'b1;
                    default: ;
                endcase
                case ({take_write && write_owner == 1'(owner), take_b && bid[0] == 1'(owner)})
                    2'b10: write_count[owner] <= write_count[owner] + 1'b1;
                    2'b01: write_count[owner] <= write_count[owner] - 1'b1;
                    default: ;
                endcase
            end
        end
    end
endmodule
