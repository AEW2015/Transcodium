module tile_bytes #(
    parameter int AW = 13,
    parameter bit PACKED_ULTRARAM = 0,
    parameter bit NO_FLUSH_FAST_PATH = 0,
    parameter bit RETIRE_NO_FLUSH_AT_COMMIT = 0
)(
    input logic clk, reset, start, submit, finish,
    input logic [15:0] fl, fh,
    input logic [3:0] symbol, max_symbol,
    output logic ready, done, error,
    input logic [AW-1:0] read_address,
    output logic [7:0] read_data,
    output logic [AW:0] size
);
    typedef enum logic [2:0] {IDLE, WAIT_RANGE, TAKE, CARRY_READ, CARRY_WRITE, APPEND} state_t;
    state_t state;
    logic clear_range, symbol_ready, result_valid, commit_without_payload;
    logic [15:0] range_state;
    logic [63:0] low_state, flush_word, chunk;
    logic signed [7:0] count_state;
    logic [3:0] flush_bytes, remaining;
    logic [AW-1:0] carry_address;
    logic finishing;

    wire [7:0] final_bits = count_state + 8'sd10;
    wire [3:0] final_bytes = 4'((final_bits + 8'd7) >> 3);
    wire signed [7:0] final_shift = count_state + 8'sd24 -
                                    $signed({1'b0, final_bytes, 3'b0});
    wire [63:0] endpoint = ((low_state + 64'h3fff) & ~64'h3fff) | 64'h4000;
    wire [63:0] final_chunk = endpoint >> final_shift[5:0];
    wire [63:0] payload = (state == TAKE && finishing) ? final_chunk : flush_word;
    wire [3:0] bytes_to_write = finishing ? final_bytes : flush_bytes;
    wire [5:0] carry_bit = {bytes_to_write[2:0],3'b0};
    wire [5:0] byte_shift = {remaining[2:0] - 3'd1,3'b0};
    wire carry_in = bytes_to_write != 0 && payload[carry_bit];
    wire retire_without_take = state == WAIT_RANGE &&
        (commit_without_payload || (NO_FLUSH_FAST_PATH && result_valid && flush_bytes == 0));

    assign ready = state == IDLE && symbol_ready && !done && !error;
    assign clear_range = reset || start;

    entropy_step #(.RETIRE_NO_FLUSH_AT_COMMIT(RETIRE_NO_FLUSH_AT_COMMIT)) range_encoder (
        .clk, .reset(clear_range), .symbol_valid(submit && ready), .symbol_ready,
        .fl, .fh, .symbol, .max_symbol, .result_valid,
        .result_ready((state == TAKE && !finishing) || retire_without_take), .commit_without_payload,
        .range_state, .low_state, .count_state, .flush_bytes, .flush_word
    );

    wire writing_carry = state == CARRY_WRITE;
    wire write_en = writing_carry || (state == APPEND && !size[AW]);
    wire [AW-1:0] write_address = writing_carry ? carry_address : size[AW-1:0];
    wire [7:0] write_data = writing_carry ? read_data + 1'b1 : 8'(chunk >> byte_shift);
    wire [AW-1:0] selected_read = state == CARRY_READ ? carry_address : read_address;

    if (PACKED_ULTRARAM) begin : packed_tile
        // Carry reads and egress reads are scheduled between byte writes.
        logic [2:0] read_lane;
        wire [63:0] read_word;
        wire [AW-4:0] word_address = write_en ? write_address[AW-1:3] : selected_read[AW-1:3];
        wire [7:0] byte_enables = write_en ? 8'h1 << write_address[2:0] : '0;
        xpm_memory_spram #(
            .ADDR_WIDTH_A(AW-3), .MEMORY_SIZE(8*(1<<AW)), .MEMORY_PRIMITIVE("ultra"),
            .READ_DATA_WIDTH_A(64), .WRITE_DATA_WIDTH_A(64), .BYTE_WRITE_WIDTH_A(8),
            .WRITE_MODE_A("no_change"), .READ_LATENCY_A(1), .USE_MEM_INIT(0), .SIM_ASSERT_CHK(1)
        ) storage (
            .clka(clk), .rsta(1'b0), .ena(1'b1), .regcea(1'b1), .wea(byte_enables),
            .addra(word_address), .dina({8{write_data}}), .douta(read_word),
            .injectsbiterra(1'b0), .injectdbiterra(1'b0), .sleep(1'b0), .sbiterra(), .dbiterra()
        );
        always_ff @(posedge clk) if (!write_en) read_lane <= selected_read[2:0];
        assign read_data = read_word[8*read_lane +: 8];
    end else begin : block_tile
        (* ram_style="block" *) logic [7:0] data [0:(1<<AW)-1];
        always_ff @(posedge clk) begin
            read_data <= data[selected_read];
            if (write_en) data[write_address] <= write_data;
        end
    end

    always_ff @(posedge clk) begin
        if (clear_range) begin
            state <= IDLE;
            done <= 0;
            error <= 0;
            size <= 0;
            finishing <= 0;
        end else begin
            case (state)
                IDLE: if (submit && ready) begin
                          if (fl > 16'h8000 || fh > fl || symbol > max_symbol)
                              error <= 1;
                          else state <= WAIT_RANGE;
                      end else if (finish && ready) begin
                          finishing <= 1;
                          state <= TAKE;
                      end
                WAIT_RANGE: if (retire_without_take) state <= IDLE;
                            else if (result_valid) state <= TAKE;
                TAKE: begin
                    chunk <= payload;
                    remaining <= bytes_to_write;
                    if (bytes_to_write == 0) begin
                        state <= IDLE;
                        done <= finishing;
                    end else if (carry_in && size == 0) begin
                        state <= IDLE;
                        error <= 1;
                    end else if (carry_in) begin
                        carry_address <= size[AW-1:0] - 1'b1;
                        state <= CARRY_READ;
                    end else state <= APPEND;
                end
                CARRY_READ: state <= CARRY_WRITE;
                CARRY_WRITE: if (read_data == 8'hff && carry_address == 0) begin
                        error <= 1;
                        state <= IDLE;
                    end else if (read_data == 8'hff) begin
                        carry_address <= carry_address - 1'b1;
                        state <= CARRY_READ;
                    end else state <= APPEND;
                APPEND: if (size[AW]) begin
                        error <= 1;
                        state <= IDLE;
                    end else begin
                        size <= size + 1'b1;
                        remaining <= remaining - 1'b1;
                        if (remaining == 1) begin
                            state <= IDLE;
                            done <= finishing;
                        end
                    end
                default: state <= IDLE;
            endcase
        end
    end
endmodule
