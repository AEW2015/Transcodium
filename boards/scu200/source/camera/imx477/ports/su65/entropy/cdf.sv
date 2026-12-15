    // Each compact context starts with a count and continues with max_symbol
    // nonzero descending CDF entries. The terminal zero is implicit. The lower
    // half of one 2Kx16 RAM holds immutable Q80 defaults, the upper half the
    // current tile. Start the next symbol only after its predecessor retires.
    (* ram_style = "block" *) logic [15:0] words [0:2047];
    function automatic logic [9:0] base_of(input logic [9:0] addr);
        case (addr)
            // @CONTEXTS@
            default: base_of = 10'd1023;
        endcase
    endfunction
    initial begin
        // @DEFAULTS@
    end

    typedef enum logic [2:0] {IDLE, COPY, COUNT, ENTRY, HOLD} phase_t;
    phase_t phase;
    logic [9:0] cursor, destination;
    logic [15:0] previous;
    logic [3:0] index;
    logic [2:0] rate;
    logic adapt_q;
    wire accept = in_valid && in_ready;
    wire load = load_valid && load_ready;
    wire [9:0] source = phase == IDLE ? (load ? load_address : base_of(in_address)) : cursor;
    wire [15:0] delta = index < symbol ? 16'd32768 - previous : previous;
    wire [15:0] step_size = delta >> rate;
    wire [15:0] adjusted = index < symbol ? previous + step_size : previous - step_size;
    wire [5:0] next_count = previous[5:0] + 6'(previous[5:0] < 32);
    wire [15:0] write_word = phase == COPY ? previous :
                             phase == COUNT ? {10'd0,next_count} : adjusted;
    wire write_enable = !reset && (phase == COPY || (adapt_q && (phase == COUNT || phase == ENTRY)));
    assign load_ready = !reset && phase == IDLE;
    assign in_ready = load_ready && !load_valid;
    assign out_valid = !reset && phase == HOLD;

    always_ff @(posedge clk) begin
        if (accept || load || phase == COUNT || (phase == ENTRY && index+1'b1 < max_symbol)) begin
            previous <= words[{!load,source}];
            destination <= source;
        end
        if (write_enable) words[{1'b1,destination}] <= write_word;
    end

    always_ff @(posedge clk) begin
        if (reset) phase <= IDLE;
        else case (phase)
            IDLE: if (load) phase <= COPY;
                  else if (accept) begin
                      phase <= COUNT;
                      cursor <= source + 1'b1;
                      symbol <= in_symbol;
                      max_symbol <= in_max_symbol;
                      adapt_q <= adapt;
                      fl <= 16'd32768;
                      fh <= 0;
                  end
            COPY: phase <= IDLE;
            COUNT: begin
                rate <= 3'd4 + {1'b0,previous[5:4]} + 3'(max_symbol >= 3);
                cursor <= cursor + 1'b1;
                index <= 0;
                phase <= ENTRY;
            end
            ENTRY: begin
                if (index+1'b1 == symbol) fl <= previous;
                if (index == symbol) fh <= previous;
                index <= index + 1'b1;
                cursor <= cursor + 1'b1;
                if (index+1'b1 == max_symbol) phase <= HOLD;
            end
            HOLD: if (out_ready) phase <= IDLE;
            default: phase <= IDLE;
        endcase
    end
endmodule
