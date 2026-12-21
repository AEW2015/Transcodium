// AV1 multi-symbol range encoder. Input inverse CDF endpoints are Q15.
// One transaction encodes one complete tile. A tile is retained until every
// possible backward carry has settled, then may be drained under backpressure.
module av1_tile_range_writer #(
    parameter int CAPACITY = 8192,
    localparam int ADDR_BITS = CAPACITY < 2 ? 1 : $clog2(CAPACITY)
) (
    input logic clk, rst,
    input logic in_valid,
    output logic in_ready,
    input logic finish,
    input logic [15:0] icdf_before, icdf_after,
    input logic [3:0] symbol_index,
    input logic [4:0] alphabet_size,
    output logic out_valid,
    input logic out_ready,
    output logic [7:0] out_byte,
    output logic out_last,
    output logic [ADDR_BITS:0] tile_length,
    output logic error
);
    typedef enum logic [3:0] {
        ACCEPT, SCALE, INTERVAL, NORMALIZE, SHIFT, BYPASS_UPDATE, SPILL, PATCH_READ, PATCH_WRITE, DRAIN, FAILED
    } state_t;
    state_t state;
    logic [7:0] mem [0:CAPACITY-1];
    logic [ADDR_BITS-1:0] patch_addr, rd_addr, ram_addr;
    logic ram_write, ram_read, spill_byte, append_byte;
    logic [7:0] ram_wdata, ram_q;
    logic [ADDR_BITS:0] used;
    logic [39:0] low;
    logic [15:0] rng;
    logic signed [6:0] count;
    logic finishing;
    (* preserve *) logic [5:0] upper_offset, lower_offset;
    (* preserve *) logic [15:0] upper_endpoint, lower_endpoint, scale_rng;
    logic [16:0] upper_scaled, lower_scaled, interval, low_increment;
    (* preserve *) logic equiprobable;
    logic [16:0] split_half, complementary_half;
    logic [1:0] bypass_shift;
    logic [39:0] unshifted_low;
    logic [3:0] shift_amt;
    logic [5:0] byte_shift;
    logic [8:0] carry_byte;
    logic [39:0] byte_mask;

    // Log2 is never evaluated on an admitted zero-width interval.
    function automatic logic [3:0] leading_zeros(input logic [15:0] value);
        logic [3:0] n;
        n = 0;
        for (int i = 15; i >= 0; i--)
            if (value[i]) return 4'(15-i);
        return n;
    endfunction

    // Explicit extensions also cover n=16 and the upper endpoint 32768.
    function automatic logic [16:0] scaled(input logic [15:0] range_now,
                                           input logic [15:0] endpoint,
                                           input logic [5:0] offset);
        logic [17:0] product;
        product = 18'(range_now[15:8]) * 18'(endpoint[15:6]);
        return 17'(product >> 1) + (17'(offset) << 2);
    endfunction

    always_comb begin
        byte_shift = 6'(7'sd16 + count);
        carry_byte = 9'(low >> byte_shift);
        byte_mask = ~(40'hffffffffff << byte_shift);
    end

    // For a binary inverse CDF [16384,0] the general SCALE expression is
    // exactly (rng[15:8]*256 >> 1) + 4. Both possible intervals lie between
    // 16380 and 32891 inclusive. They require zero, one or two shifts.
    assign split_half = {2'b0,rng[15:8],7'd4};
    assign complementary_half = {1'b0,rng} - split_half;
    assign bypass_shift = interval[15] ? 0 : interval[14] ? 1 : 2;
    assign spill_byte = finishing ? count > -7'sd10 : count >= 0;
    assign append_byte = used < (ADDR_BITS+1)'(CAPACITY) && !(carry_byte[8] && used == 0);

    // The byte array has one physical, synchronous address port. Carry repair
    // and the final drain are mutually exclusive with appends. Reading the
    // first byte on the transition to DRAIN avoids a bubble at tile start.
    always_comb begin
        ram_read = 0;
        ram_write = 0;
        ram_addr = '0;
        ram_wdata = carry_byte[7:0];
        case (state)
            SPILL: if (spill_byte) begin
                ram_addr = used[ADDR_BITS-1:0];
                ram_write = append_byte;
            end else ram_read = finishing;
            PATCH_READ: begin
                ram_addr = patch_addr;
                ram_read = 1;
            end
            PATCH_WRITE: begin
                ram_addr = patch_addr;
                ram_wdata = ram_q + 1'b1;
                ram_write = 1;
            end
            DRAIN: begin
                ram_addr = rd_addr + 1'b1;
                ram_read = out_ready && !out_last;
            end
            default: ;
        endcase
    end

    // No reset or clear on the RAM or its output. Each admitted address has
    // already been written. Holding ram_q also holds the offered output byte.
    always_ff @(posedge clk) begin
        if (ram_write)
            mem[ram_addr] <= ram_wdata;
        else if (ram_read)
            ram_q <= mem[ram_addr];
    end

    // SCALE uses the inputs sampled at the preceding token acceptance.
    // Keeping this boundary independent of admission also keeps the DSP
    // inputs independent of token shape and CDF validation enables.
    always_ff @(posedge clk) begin
        upper_endpoint <= icdf_before;
        lower_endpoint <= icdf_after;
        scale_rng <= rng;
        upper_offset <= 6'(alphabet_size) - 6'(symbol_index);
        lower_offset <= 6'(alphabet_size) - 6'(symbol_index) - 1'b1;
        equiprobable <= alphabet_size == 2 &&
            ((symbol_index == 0 && icdf_before == 32768 && icdf_after == 16384) ||
             (symbol_index == 1 && icdf_before == 16384 && icdf_after == 0));
    end

    // Only INTERVAL consumes the product from SCALE.
    always_ff @(posedge clk) begin
        upper_scaled <= upper_endpoint == 16'd32768 ?
                        {1'b0, scale_rng} : scaled(scale_rng, upper_endpoint, upper_offset);
        lower_scaled <= scaled(scale_rng, lower_endpoint, lower_offset);
    end

    // After SHIFT, a negative count means this symbol has no more bytes
    // to spill. Both the updated low and range are already registered, and
    // the byte RAM is idle. The next token (including finish) can start here.
    assign in_ready = state == ACCEPT || (state == SPILL && !finishing && count[6]);
    assign out_valid = state == DRAIN;
    assign out_byte = ram_q;
    assign out_last = out_valid && {1'b0,rd_addr} + 1'b1 == used;
    assign tile_length = used;
    assign error = state == FAILED;

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= ACCEPT;
            used <= '0;
            low <= '0;
            rng <= 16'h8000;
            count <= -7'sd9;
            rd_addr <= '0;
            patch_addr <= '0;
            finishing <= 0;
        end else if (in_valid && in_ready) begin
            if (finish) begin
                low <= ((low + 40'h3fff) & ~40'h3fff) | 40'h4000;
                finishing <= 1;
                state <= SPILL;
            end else if (alphabet_size < 2 || alphabet_size > 16 ||
                         5'(symbol_index) >= alphabet_size ||
                         icdf_before > 32768 || icdf_after > icdf_before) begin
                state <= FAILED;
            end else state <= SCALE;
        end else case (state)
            ACCEPT: ;
            SCALE: if (equiprobable) begin
                // Symbol zero uses the uppermost interval, with zero offset.
                interval <= upper_endpoint[15] ? complementary_half : split_half;
                low_increment <= upper_endpoint[15] ? 17'd0 : complementary_half;
                state <= BYPASS_UPDATE;
            end else state <= INTERVAL;
            INTERVAL: begin
                interval <= upper_scaled - lower_scaled;
                low_increment <= 17'(rng) - upper_scaled;
                state <= upper_scaled > 17'(rng) || lower_scaled >= upper_scaled ? FAILED : NORMALIZE;
            end
            NORMALIZE: begin
                unshifted_low <= low + 40'(low_increment);
                shift_amt <= leading_zeros(interval[15:0]);
                state <= SHIFT;
            end
            SHIFT: begin
                low <= unshifted_low << shift_amt;
                rng <= 16'(interval << shift_amt);
                count <= count + $signed({3'b0,shift_amt});
                state <= SPILL;
            end
            BYPASS_UPDATE: begin
                low <= (low + 40'(low_increment)) << bypass_shift;
                rng <= 16'(interval << bypass_shift);
                count <= count + $signed({5'b0,bypass_shift});
                state <= SPILL;
            end
            SPILL: begin
                if (spill_byte) begin
                    if (!append_byte) begin
                        state <= FAILED;
                    end else begin
                        low <= low & byte_mask;
                        count <= count - 7'sd8;
                        used <= used + 1'b1;
                        if (carry_byte[8]) begin
                            patch_addr <= used[ADDR_BITS-1:0] - 1'b1;
                            state <= PATCH_READ;
                        end
                    end
                end else state <= finishing ? DRAIN : ACCEPT;
            end
            PATCH_READ: state <= PATCH_WRITE;
            PATCH_WRITE: begin
                if (ram_q != 8'hff) state <= SPILL;
                else if (patch_addr == 0) state <= FAILED;
                else begin
                    patch_addr <= patch_addr - 1'b1;
                    state <= PATCH_READ;
                end
            end
            DRAIN: if (out_ready) begin
                if (out_last) begin
                    state <= ACCEPT;
                    used <= '0;
                    low <= '0;
                    rng <= 16'h8000;
                    count <= -7'sd9;
                    finishing <= 0;
                    rd_addr <= '0;
                end else rd_addr <= rd_addr + 1'b1;
            end
            default: state <= FAILED;
        endcase
    end
endmodule
