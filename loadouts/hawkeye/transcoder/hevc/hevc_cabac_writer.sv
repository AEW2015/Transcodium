// Byte-oriented HEVC arithmetic writer. Contexts persist across a PCM restart.
module hevc_cabac_writer (
    input  logic       clk, reset,
    input  logic       picture_start, picture_predicted, restart,
    input  logic       bin_valid,
    output logic       bin_ready,
    input  logic [1:0] bin_kind,       // context, bypass, termination, flush
    input  logic [3:0] bin_context,
    input  logic       bin_value,      // flush value selects the stop bit before alignment
    output logic       byte_valid,
    input  logic       byte_ready,
    output logic [7:0] byte_data,
    output logic       flush_last
);
    `include "hevc_cabac_tables.svh"

    localparam int InitialValue [9] = '{184, 184, 63, 94, 141, 197, 185, 201, 149};
    typedef enum logic [1:0] {ACCEPT, DELAYED, FLUSH_TAIL} state_t;
    state_t state;

    logic [6:0] ctx [9];
    logic [8:0] range_value, short_range, next_range;
    logic [31:0] low, pre_low, next_low, masked_low;
    logic [4:0] bits_left, next_bits, normalized_bits;
    logic [7:0] buffered, emit_head, emit_fill;
    logic [16:0] delayed_count, emit_count;
    logic [31:0] boundary, finish_low, tail_value, aligned_tail;
    logic [4:0] tail_bits, tail_padding;
    logic [15:0] tail_bytes;
    logic tail_two, carry_finish, emit_first, finishing;
    logic [31:0] packed_lps;
    logic [7:0] least_range;
    logic [6:0] model;
    logic [8:0] lead_byte;
    logic [2:0] shift_count;
    logic least_bin, spill;

    function automatic logic [6:0] initial_context(input int value);
        int slope, intercept, probability;
        slope = (value >> 4) * 5 - 45;
        intercept = (value & 15) * 8 - 16;
        probability = ((slope * 24) >>> 4) + intercept;
        if (probability < 1) probability = 1;
        if (probability > 126) probability = 126;
        return probability >= 64 ? {6'(probability - 64), 1'b1} : {6'(63 - probability), 1'b0};
    endfunction

    function automatic logic [2:0] renormalize(input logic [8:0] value);
        casez (value)
            9'b1????????: return 3'd0;
            9'b01???????: return 3'd1;
            9'b001??????: return 3'd2;
            9'b0001?????: return 3'd3;
            9'b00001????: return 3'd4;
            9'b000001???: return 3'd5;
            9'b0000001??: return 3'd6;
            default: return 3'd7;
        endcase
    endfunction

    assign bin_ready = !reset && state == ACCEPT;
    assign byte_valid = !reset && state != ACCEPT;
    assign byte_data = state == FLUSH_TAIL ? tail_bytes[15:8] : emit_first ? emit_head : emit_fill;
    assign flush_last = byte_valid && state == FLUSH_TAIL && !tail_two;
    assign model = ctx[bin_context];
    assign packed_lps = RANGE_LPS[model[6:1]];
    assign least_range = packed_lps[8 * (3 - int'(range_value[7:6])) +: 8];
    assign least_bin = bin_value != model[0];

    always_comb begin
        short_range = range_value;
        pre_low = low;
        case (bin_kind)
            2'd0: begin
                short_range = range_value - {1'b0, least_range};
                if (least_bin) begin
                    pre_low = low + 32'(short_range);
                    short_range = {1'b0, least_range};
                end
            end
            2'd2: begin
                short_range = range_value - 9'd2;
                if (bin_value) begin
                    pre_low = low + 32'(short_range);
                    short_range = 9'd2;
                end
            end
            default: ;
        endcase
        shift_count = bin_kind == 2'd1 ? 3'd1 : renormalize(short_range);
        next_range = bin_kind == 2'd1 ? range_value : short_range << shift_count;
        next_low = (pre_low << shift_count) + (bin_kind == 2'd1 && bin_value ? 32'(range_value) : 32'd0);
        next_bits = bits_left - {2'b0, shift_count};
        spill = next_bits < 12;
        normalized_bits = spill ? next_bits + 5'd8 : next_bits;
        lead_byte = 9'(next_low >> (24 - int'(next_bits)));
        masked_low = spill ? next_low & (32'hffffffff >> normalized_bits) : next_low;
    end

    assign boundary = 32'd1 << (32 - int'(bits_left));
    assign carry_finish = (low & boundary) != 0;
    assign finish_low = carry_finish ? low - boundary : low;
    assign tail_bits = 5'd24 - bits_left + {4'b0, bin_value};
    assign tail_value = bin_value ? ((finish_low >> 8) << 1) | 32'd1 : finish_low >> 8;
    assign tail_padding = 5'd16 - tail_bits;
    assign aligned_tail = tail_value << tail_padding;

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= ACCEPT;
            low <= 0;
            range_value <= 9'd510;
            bits_left <= 5'd23;
            buffered <= 8'hff;
            delayed_count <= 0;
            finishing <= 0;
        end else if (picture_start || restart) begin
            low <= 0;
            range_value <= 9'd510;
            bits_left <= 5'd23;
            buffered <= 8'hff;
            delayed_count <= 0;
            if (picture_start) begin
                ctx[0] <= picture_predicted ? initial_context(154) : initial_context(InitialValue[0]);
                for (int index = 1; index < 9; index++) ctx[index] <= initial_context(InitialValue[index]);
            end
        end else begin
            case (state)
                ACCEPT: if (bin_valid) begin
                    if (bin_kind == 2'd3) begin
                        tail_bytes <= aligned_tail[15:0];
                        tail_two <= tail_bits > 8;
                        finishing <= 1;
                        if (delayed_count != 0 || carry_finish) begin
                            emit_head <= buffered + {7'b0, carry_finish};
                            emit_fill <= carry_finish ? 8'h00 : 8'hff;
                            emit_first <= 1;
                            emit_count <= delayed_count == 0 ? 17'd1 : delayed_count;
                            state <= DELAYED;
                        end else state <= FLUSH_TAIL;
                    end else begin
                        low <= masked_low;
                        range_value <= next_range;
                        bits_left <= normalized_bits;
                        if (bin_kind == 2'd0) begin
                            if (least_bin) ctx[bin_context] <= {NEXT_LPS[model[6:1]], model[0] ^ (model[6:1] == 0)};
                            else if (model[6:1] < 62) ctx[bin_context] <= model + 7'd2;
                        end
                        if (spill) begin
                            if (lead_byte == 9'h0ff) delayed_count <= delayed_count + 1'b1;
                            else begin
                                buffered <= lead_byte[7:0];
                                delayed_count <= 1;
                                if (delayed_count != 0) begin
                                    emit_head <= buffered + {7'b0, lead_byte[8]};
                                    emit_fill <= lead_byte[8] ? 8'h00 : 8'hff;
                                    emit_first <= 1;
                                    emit_count <= delayed_count;
                                    state <= DELAYED;
                                end
                            end
                        end
                    end
                end
                DELAYED: if (byte_ready) begin
                    emit_first <= 0;
                    emit_count <= emit_count - 1'b1;
                    if (emit_count == 1) state <= finishing ? FLUSH_TAIL : ACCEPT;
                end
                FLUSH_TAIL: if (byte_ready) begin
                    tail_bytes <= {tail_bytes[7:0], 8'b0};
                    tail_two <= 0;
                    if (!tail_two) begin
                        state <= ACCEPT;
                        finishing <= 0;
                    end
                end
                default: state <= ACCEPT;
            endcase
        end
    end
endmodule
