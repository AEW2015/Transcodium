    // A single 1024 x 36 RAM holds Q80 seeds below address 512 and active
    // contexts above it. Each word adapts two 15-bit CDF entries in parallel.
    // Replicate the 6-bit count in each pair to avoid an extra count read.
    (* ram_style = "block" *) logic [35:0] words [0:1023];
    function automatic logic [8:0] base_of(input logic [9:0] addr);
        case (addr)
            // @CONTEXTS@
            default: base_of = 9'd511;
        endcase
    endfunction
    initial begin
        // @DEFAULTS@
    end

    typedef enum logic [1:0] {IDLE, COPY, PAIR, HOLD} phase_t;
    phase_t phase;
    logic [8:0] cursor, destination, write_addr;
    logic [35:0] previous;
    logic [2:0] pair_index, final_pair, rate_q;
    logic adapt_q, update_q;
    wire accept = in_valid && in_ready;
    wire load = load_valid && load_ready;
    wire [8:0] source = phase == IDLE ? (load ? load_address[8:0] : base_of(in_address)) : cursor;
    wire [5:0] count = previous[35:30];
    wire [3:0] lower_index = {pair_index,1'b0};
    wire [3:0] higher_index = {pair_index,1'b1};
    wire [3:0] next_index = lower_index + 4'd2;
    wire [3:0] last_index = in_max_symbol - 1'b1;
    // The color and partition modes in av1_fixed_tile have one invariant
    // symbol per address. Entries above its upper pair are never observed.
    // All coefficient contexts adapt every pair, including future symbols.
    wire [2:0] last_needed = in_address[9] && in_symbol < in_max_symbol ?
                             in_symbol[3:1] : last_index[3:1];

    logic [5:0] updated_count;
    wire [29:0] adjusted;
    for (genvar lane=0; lane<2; lane++) begin : adapt_pair
        wire [14:0] value = previous[15*lane+:15];
        wire raise = {pair_index,1'(lane)} < symbol;
        logic [15:0] delta_q;
        logic [14:0] value_q;
        logic raise_q;
        always_ff @(posedge clk) begin
            value_q <= value;
            raise_q <= raise;
            delta_q <= raise ? 16'd32768 - {1'b0,value} : {1'b0,value};
        end
        wire [14:0] step_size = 15'(delta_q >> rate_q);
        assign adjusted[15*lane+:15] = raise_q ? value_q + step_size : value_q - step_size;
    end

    assign load_ready = !reset && phase == IDLE;
    assign in_ready = load_ready && !load_valid;
    assign out_valid = !reset && phase == HOLD;
    wire [8:0] write_index = phase == COPY ? destination : write_addr;
    wire [35:0] write_word = phase == COPY ? previous : {updated_count,adjusted};
    always_ff @(posedge clk) begin
        if (accept || load || (phase == PAIR && pair_index != final_pair)) begin
            previous <= words[{!load,source}];
            destination <= source;
        end
        // The final pair writes during HOLD. No subsequent read can start
        // until it has committed, including two uses of the same context.
        if (!reset && (phase == COPY || update_q)) words[{1'b1,write_index}] <= write_word;
        update_q <= !reset && phase == PAIR && adapt_q;
        write_addr <= destination;
        updated_count <= count + 6'(count < 32);
        rate_q <= 3'd4 + {1'b0,count[5:4]} + 3'(max_symbol >= 3);
    end

    always_ff @(posedge clk) begin
        if (reset) phase <= IDLE;
        else case (phase)
            IDLE: if (load) phase <= COPY;
                  else if (accept) begin
                      phase <= PAIR;
                      cursor <= source + 1'b1;
                      symbol <= in_symbol;
                      max_symbol <= in_max_symbol;
                      adapt_q <= adapt;
                      pair_index <= 0;
                      final_pair <= last_needed;
                      fl <= 16'd32768;
                      fh <= 0;
                  end
            COPY: phase <= IDLE;
            PAIR: begin
                if (higher_index == symbol) fl <= {1'b0,previous[14:0]};
                else if (next_index == symbol) fl <= {1'b0,previous[29:15]};
                if (lower_index == symbol) fh <= {1'b0,previous[14:0]};
                else if (higher_index == symbol) fh <= {1'b0,previous[29:15]};
                pair_index <= pair_index + 1'b1;
                cursor <= cursor + 1'b1;
                if (pair_index == final_pair) phase <= HOLD;
            end
            HOLD: if (out_ready) phase <= IDLE;
            default: phase <= IDLE;
        endcase
    end
endmodule
