// One native slice lane, one 32-byte reference beat per request, and one downstream AXI ID.
module avc_bank_a_reference_cache (
    input logic clk, reset,
    input logic generation_valid,
    output logic generation_ready,
    input logic [31:0] generation,

    input logic request_valid,
    output logic request_ready,
    input logic [32:0] request_address,
    output logic response_valid,
    input logic response_ready,
    output logic [255:0] response_data,
    output logic [1:0] response_status,

    output logic bank_arvalid,
    input logic bank_arready,
    output logic [32:0] bank_araddr,
    input logic bank_rvalid,
    output logic bank_rready,
    input logic [255:0] bank_rdata,
    input logic [1:0] bank_rresp,
    input logic bank_rlast,
    output logic protocol_error
);
    localparam int LINES = 64;
    localparam int CREDITS = 4;
    typedef logic [5:0] index_t;
    typedef logic [21:0] tag_t;
    typedef logic [1:0] ticket_t;
    typedef logic [2:0] count_t;

    (* ramstyle = "M20K, no_rw_check" *) logic [255:0] cache_data [LINES];
    tag_t cache_tag [LINES];
    logic [LINES-1:0] valid_line;
    logic [31:0] active_generation;
    logic configured, miss_held;
    index_t request_line, fill_line;
    tag_t request_tag, fill_tag;

    ticket_t read_ticket, write_ticket, miss_read, miss_write;
    ticket_t miss_ticket [CREDITS];
    index_t miss_line [CREDITS];
    tag_t miss_tag [CREDITS];
    count_t used, pending_misses;
    logic [CREDITS-1:0] response_buffered;
    logic [255:0] saved_response [CREDITS];
    logic [1:0] saved_status [CREDITS];

    logic hit_available;
    ticket_t hit_ticket;
    logic [255:0] hit_data;
    logic can_offer, bad_address, hit, collision, good_fill;
    logic admitted, admitted_hit, issued, retires, returned, new_generation;
    logic head_hit, head_return;
    logic [1:0] return_status;

    assign request_line = request_address[10:5] ^ request_address[17:12];
    assign request_tag = request_address[32:11];
    assign fill_line = miss_line[miss_read];
    assign fill_tag = miss_tag[miss_read];
    assign bad_address = request_address[4:0] != 0;
    assign hit = !miss_held && !bad_address && valid_line[request_line] &&
                 cache_tag[request_line] == request_tag;
    assign collision = hit && good_fill && request_line == fill_line;
    assign generation_ready = !reset && used == 0 && !miss_held;
    assign new_generation = generation_valid && generation_ready;
    assign can_offer = !reset && configured && (!generation_valid || miss_held) && used < count_t'(CREDITS);
    assign request_ready = can_offer && (hit ? !collision : bad_address || bank_arready);
    assign admitted = request_valid && request_ready;
    assign admitted_hit = admitted && hit;

    assign bank_arvalid = can_offer && request_valid && !hit && !bad_address;
    assign bank_araddr = request_address;
    assign issued = bank_arvalid && bank_arready;
    assign bank_rready = !reset;
    assign returned = bank_rvalid && bank_rready && pending_misses != 0;
    assign return_status = bank_rlast ? bank_rresp : 2'b10;
    assign good_fill = returned && return_status == 0;

    assign head_hit = hit_available && hit_ticket == read_ticket;
    assign head_return = returned && miss_ticket[miss_read] == read_ticket;
    assign response_valid = !reset && used != 0 && (head_hit || head_return || response_buffered[read_ticket]);
    assign retires = response_valid && response_ready;
    always_comb begin
        response_data = saved_response[read_ticket];
        response_status = saved_status[read_ticket];
        if (head_hit) begin
            response_data = hit_data;
            response_status = 0;
        end else if (head_return) begin
            response_data = bank_rdata;
            response_status = return_status;
        end
    end

    always_ff @(posedge clk) begin
        if (admitted_hit) hit_data <= cache_data[request_line];
        if (good_fill) cache_data[fill_line] <= bank_rdata;
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            valid_line <= '0;
            active_generation <= 0;
            configured <= 0;
            miss_held <= 0;
            read_ticket <= 0;
            write_ticket <= 0;
            miss_read <= 0;
            miss_write <= 0;
            used <= 0;
            pending_misses <= 0;
            response_buffered <= '0;
            hit_available <= 0;
            hit_ticket <= 0;
            protocol_error <= 0;
        end else begin
            if (new_generation) begin
                if (!configured || active_generation != generation) valid_line <= '0;
                active_generation <= generation;
                configured <= 1;
            end
            if (bank_arvalid) miss_held <= !bank_arready;
            if (good_fill) begin
                valid_line[fill_line] <= 1;
                cache_tag[fill_line] <= fill_tag;
            end

            hit_available <= admitted_hit;
            if (admitted_hit) hit_ticket <= write_ticket;
            if (hit_available) begin
                saved_response[hit_ticket] <= hit_data;
                saved_status[hit_ticket] <= 0;
                response_buffered[hit_ticket] <= 1;
            end
            if (returned) begin
                saved_response[miss_ticket[miss_read]] <= bank_rdata;
                saved_status[miss_ticket[miss_read]] <= return_status;
                response_buffered[miss_ticket[miss_read]] <= 1;
                miss_read <= miss_read + 1'b1;
            end
            if (issued) begin
                miss_ticket[miss_write] <= write_ticket;
                miss_line[miss_write] <= request_line;
                miss_tag[miss_write] <= request_tag;
                miss_write <= miss_write + 1'b1;
            end
            if (retires) read_ticket <= read_ticket + 1'b1;
            if (admitted) begin
                response_buffered[write_ticket] <= bad_address;
                write_ticket <= write_ticket + 1'b1;
                if (bad_address) begin
                    saved_response[write_ticket] <= 0;
                    saved_status[write_ticket] <= 2'b10;
                end
            end
            if ((bank_rvalid && (!bank_rlast || pending_misses == 0)) || (admitted && bad_address))
                protocol_error <= 1;

            case ({admitted, retires})
                2'b10: used <= used + 1'b1;
                2'b01: used <= used - 1'b1;
                default: begin end
            endcase
            case ({issued, returned})
                2'b10: pending_misses <= pending_misses + 1'b1;
                2'b01: pending_misses <= pending_misses - 1'b1;
                default: begin end
            endcase
        end
    end
endmodule
