// Ordered credit window for the native EMIF read-data return. Split each
// AXI burst into ordered 32-byte reads and reserve all response storage first.
module hawkeye_emif_read_window #(
    parameter int MEM_WIDTH = 256,
    parameter int MEM_ADDR_WIDTH = 25,
    parameter logic [63:0] BANK_BASE = 64'd0,
    parameter logic [63:0] RANGE_BASE = BANK_BASE,
    parameter logic [63:0] RANGE_SIZE = 64'h0100_0000,
    parameter int DEPTH = 16
) (
    input logic clk,
    input logic reset_n,
    input logic calibrated,
    output logic idle,
    input logic arvalid,
    output logic arready,
    input logic [63:0] araddr,
    input logic [7:0] arlen,
    input logic [6:0] arid,
    output logic rvalid,
    input logic rready,
    output logic rlast,
    output logic [1:0] rresp,
    output logic [6:0] rid,
    output logic [255:0] rdata,

    output logic amm_read,
    output logic [MEM_ADDR_WIDTH-1:0] amm_address,
    input logic amm_ready,
    input logic amm_readdatavalid,
    input logic [MEM_WIDTH-1:0] amm_readdata
);
    localparam int INDEX_BITS = $clog2(DEPTH);
    localparam int MEM_SHIFT = $clog2(MEM_WIDTH / 8);
    localparam logic [64:0] BANK_END = {1'b0, BANK_BASE} + (65'd1 << (MEM_ADDR_WIDTH + MEM_SHIFT));
    localparam logic [64:0] RANGE_END = {1'b0, RANGE_BASE} + {1'b0, RANGE_SIZE};
    logic command_check, current_valid, current_bad;
    logic [63:0] current_address;
    logic [7:0] current_remaining;
    logic [6:0] current_id;

    logic [INDEX_BITS-1:0] reserve_index, publish_index, tag_out, tag_in;
    logic [INDEX_BITS:0] reserved_count, return_count;
    logic [DEPTH-1:0] bank_half, filled, error_word, last_word;
    logic [6:0] word_id[DEPTH];
    logic [255:0] word_data[DEPTH];
    logic [INDEX_BITS-1:0] return_slot[DEPTH];

    wire [63:0] relative_address = current_address - BANK_BASE;
    wire can_reserve = calibrated && current_valid && reserved_count < (INDEX_BITS + 1)'(DEPTH);
    wire native_issue = amm_read && amm_ready;
    wire native_return = amm_readdatavalid && return_count != 0;
    wire reserved = can_reserve && (current_bad || native_issue);
    wire retired = rvalid && rready;
    // Keep the current binary destination one register before the data RAM.
    // tag_out points at the FOLLOWING tag. Skip the tag FIFO read whenever
    // the next issue is itself the next head (empty or sole-tag turnover).
    (* preserve, dont_retime *) logic [INDEX_BITS-1:0] fill_index;
    // A native issue reserves a free response slot. Return tags are
    // a subset of those reservations, so prefill their free tail locally.
    // A full tag ring is left untouched, even on a concurrent return.
    always_ff @(posedge clk)
        if (return_count < (INDEX_BITS + 1)'(DEPTH))
            return_slot[tag_in] <= reserve_index;
    wire [MEM_WIDTH-1:0] selected = amm_readdata >> ((MEM_WIDTH == 512 && bank_half[fill_index]) ? 256 : 0);

    function automatic logic valid_span(input logic [63:0] address, input logic [8:0] beats);
        logic [64:0] limit;
        limit = {1'b0, address} + {51'd0, beats, 5'd0};
        return address[4:0] == 0 && address >= BANK_BASE && address >= RANGE_BASE &&
               limit <= BANK_END && limit <= RANGE_END;
    endfunction

    assign idle = calibrated && !command_check && !current_valid && reserved_count == 0;
    assign arready = calibrated && !command_check && !current_valid;
    assign amm_read = can_reserve && !current_bad;
    assign amm_address = relative_address[MEM_SHIFT +: MEM_ADDR_WIDTH];
    assign rvalid = reserved_count != 0 && filled[publish_index];
    assign rid = word_id[publish_index];
    assign rlast = last_word[publish_index];
    assign rresp = error_word[publish_index] ? 2'b11 : 2'b00;
    // Only an ordered native return publishes data. Error responses never
    // acquire a native tag. Retire clears ownership before reuse, even on
    // wrap. Avoid driving 256 clear inputs from the metadata RAM output.
    (* preserve *) logic [DEPTH-1:0] returned_good;
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) returned_good <= '0;
        else begin
            if (native_return) returned_good[fill_index] <= 1'b1;
            if (retired) returned_good[publish_index] <= 1'b0;
        end
    end
    assign rdata = returned_good[publish_index] ? word_data[publish_index] : '0;
`ifndef SYNTHESIS
    always @(posedge clk) if (reset_n)
        assert (returned_good[publish_index] == (rvalid && !error_word[publish_index]));
`endif

    // An idle head is unobservable. Only nonempty cycles can update either
    // the word array or filled bits. Invalid AXI spans never add a tag.
    always_ff @(posedge clk) begin
        if (return_count == 0 || (native_return && return_count == 1))
            fill_index <= reserve_index;
        else if (native_return)
            fill_index <= return_slot[tag_out];
    end

    // Outstanding return credit points to a reserved, unpublished slot.
    // Sampling while waiting cannot change a visible word. The qualifying
    // native return samples its data and publishes the slot on the same edge.
    always_ff @(posedge clk) begin
        if (return_count != 0)
            word_data[fill_index] <= selected[255:0];
    end

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            command_check <= 0;
            current_valid <= 0;
            current_address <= 0;
            current_remaining <= 0;
            current_id <= 0;
            current_bad <= 0;
            reserve_index <= 0;
            publish_index <= 0;
            tag_out <= INDEX_BITS'(1);
            tag_in <= 0;
            reserved_count <= 0;
            return_count <= 0;
            filled <= 0;
        end else begin
            if (arvalid && arready) begin
                command_check <= 1;
                current_address <= araddr;
                current_remaining <= arlen;
                current_id <= arid;
            end
            // Check the staged request before reserving a native beat.
            if (command_check) begin
                command_check <= 0;
                current_valid <= 1;
                current_bad <= !valid_span(current_address, {1'b0, current_remaining} + 9'd1);
            end
            if (reserved) begin
                bank_half[reserve_index] <= relative_address[5];
                filled[reserve_index] <= current_bad;
                error_word[reserve_index] <= current_bad;
                last_word[reserve_index] <= current_remaining == 0;
                word_id[reserve_index] <= current_id;
                reserve_index <= reserve_index + 1'b1;
                if (current_remaining == 0)
                    current_valid <= 0;
                else begin
                    current_remaining <= current_remaining - 8'd1;
                    current_address <= current_address + 64'd32;
                end
            end
            if (native_issue)
                tag_in <= tag_in + 1'b1;
            if (native_return) begin
                filled[fill_index] <= 1;
                tag_out <= tag_out + 1'b1;
            end
            if (retired) begin
                filled[publish_index] <= 0;
                publish_index <= publish_index + 1'b1;
            end
            case ({reserved, retired})
                2'b10: reserved_count <= reserved_count + 1'b1;
                2'b01: reserved_count <= reserved_count - 1'b1;
                default: begin end
            endcase
            case ({native_issue, native_return})
                2'b10: return_count <= return_count + 1'b1;
                2'b01: return_count <= return_count - 1'b1;
                default: begin end
            endcase
        end
    end
endmodule
