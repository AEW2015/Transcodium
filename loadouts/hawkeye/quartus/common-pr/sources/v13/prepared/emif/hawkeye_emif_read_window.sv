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
    logic [DEPTH-1:0] filled, error_word, last_word;
    logic [6:0] word_id[DEPTH];
    logic [255:0] word_data[DEPTH];

    wire [63:0] relative_address = current_address - BANK_BASE;
    wire can_reserve = calibrated && current_valid && reserved_count < (INDEX_BITS + 1)'(DEPTH);
    wire native_issue = amm_read && amm_ready;
    wire native_return = amm_readdatavalid && return_count != 0;
    wire reserved = can_reserve && (current_bad || native_issue);
    wire retired = rvalid && rready;
    wire fill_valid;
    wire [INDEX_BITS-1:0] fill_index;
    wire [255:0] fill_data;

    if (MEM_WIDTH == 512) begin : registered_return
        logic [INDEX_BITS:0] return_meta[DEPTH];
        logic [INDEX_BITS:0] captured_meta;
        logic [511:0] captured_data;
        logic captured_valid;

        // Each native read carries its AXI slot and 256-bit half in order.
        // Native data and metadata share a one-beat pipeline that accepts
        // one return per clock. The AXI slot stays reserved through R retire.
        always_ff @(posedge clk) begin
            if (reset_n && native_issue)
                return_meta[tag_in] <= {relative_address[5], reserve_index};
            if (native_return) begin
                captured_meta <= return_meta[tag_out];
                captured_data <= amm_readdata;
            end
        end
        always_ff @(posedge clk or negedge reset_n) begin
            if (!reset_n)
                captured_valid <= 0;
            else
                captured_valid <= native_return;
        end
        assign fill_valid = captured_valid;
        assign fill_index = captured_meta[INDEX_BITS-1:0];
        assign fill_data = captured_meta[INDEX_BITS] ? captured_data[511:256] : captured_data[255:0];
    end else begin : direct_return
        logic [INDEX_BITS-1:0] return_slot[DEPTH];
        always_ff @(posedge clk) begin
            if (reset_n && native_issue)
                return_slot[tag_in] <= reserve_index;
        end
        assign fill_valid = native_return;
        assign fill_index = return_slot[tag_out];
        assign fill_data = amm_readdata[255:0];
    end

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
    assign rdata = rvalid && !error_word[publish_index] ? word_data[publish_index] : '0;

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
            tag_out <= 0;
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
            if (native_return)
                tag_out <= tag_out + 1'b1;
            if (fill_valid) begin
                word_data[fill_index] <= fill_data;
                filled[fill_index] <= 1;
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
