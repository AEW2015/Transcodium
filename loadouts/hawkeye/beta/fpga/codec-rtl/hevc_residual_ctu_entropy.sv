// Encode queued 16x16 intra CTUs. Force the 16→8→4 transform tree in the SPS.
// Planar 4:2:0 gives four luma TUs and two chroma TUs per quadrant.
module hevc_residual_ctu_entropy #(
    parameter int RESIDUAL_QP = 24
) (
    input  logic clk, reset, picture_start,
    input  logic block_valid, last_ctu,
    input  logic [255:0] levels,
    input  logic [1:0] component, quadrant, subblock,
    output logic block_ready,
    output logic byte_valid,
    input  logic byte_ready,
    output logic [7:0] byte_data,
    output logic flush_last
);
    typedef enum logic [3:0] {
        IDLE, WAIT_CTU, CU_PREFIX, ROOT_CB, ROOT_CR, CHILD_CB, CHILD_CR,
        LUMA_FLAG, LUMA_LEVELS, CB_LEVELS, CR_LEVELS, END_CTU, FINISH, DRAIN
    } state_t;
    state_t state;
    // The coefficient read is scheduled on the predecessor handshake.
    // Only the entropy sender reads the bank and releases it after END_CTU.
    logic [255:0] coefficient [64];
    logic [255:0] prefetched_levels;
    logic fetch_levels;
    logic [4:0] fetch_index;
    logic [23:0] coded [2];
    logic [1:0] bank_full, final_ctu;
    logic write_bank, emit_bank, collect_enabled;
    logic [4:0] received, store_index;
    logic [1:0] active_quadrant, active_subblock;
    logic [2:0] prefix_index;
    logic root_cb, root_cr, child_cb, child_cr, luma_coded;
    logic syntax_valid, syntax_ready, syntax_value;
    logic [1:0] syntax_kind;
    logic [5:0] syntax_context;
    logic coeff_valid, coeff_ready, emit_chroma;
    logic syntax_done, coeff_done;
    logic [4:0] quadrant_base;

    assign store_index = 5'(6 * int'(quadrant)) +
                         (component == 0 ? {3'b0, subblock} : 5'd3 + {3'b0, component});
    assign quadrant_base = 5'(6 * int'(active_quadrant));
    assign root_cb = coded[emit_bank][4] || coded[emit_bank][10] || coded[emit_bank][16] || coded[emit_bank][22];
    assign root_cr = coded[emit_bank][5] || coded[emit_bank][11] || coded[emit_bank][17] || coded[emit_bank][23];
    assign child_cb = coded[emit_bank][quadrant_base + 5'd4];
    assign child_cr = coded[emit_bank][quadrant_base + 5'd5];
    assign luma_coded = coded[emit_bank][quadrant_base + {3'b0, active_subblock}];
    assign emit_chroma = state == CB_LEVELS || state == CR_LEVELS;
    assign block_ready = !reset && collect_enabled && !bank_full[write_bank];
    assign syntax_done = syntax_valid && syntax_ready;
    assign coeff_done = coeff_valid && coeff_ready;

    always_comb begin
        syntax_valid = 1;
        syntax_context = 0;
        syntax_kind = 0;
        syntax_value = 0;
        coeff_valid = 0;
        case (state)
            CU_PREFIX: case (prefix_index)
                0: syntax_value = 1;                              // 2Nx2N intra
                1: begin syntax_context = 1; syntax_value = 1; end // most probable mode
                2: begin syntax_kind = 1; syntax_value = 1; end    // DC candidate index 1
                3: syntax_kind = 1;
                default: syntax_context = 2;                       // chroma derived from luma
            endcase
            ROOT_CB: begin syntax_context = 3; syntax_value = root_cb; end
            ROOT_CR: begin syntax_context = 3; syntax_value = root_cr; end
            CHILD_CB: begin syntax_valid = root_cb; syntax_context = 6; syntax_value = child_cb; end
            CHILD_CR: begin syntax_valid = root_cr; syntax_context = 6; syntax_value = child_cr; end
            LUMA_FLAG: begin syntax_context = 5; syntax_value = luma_coded; end
            LUMA_LEVELS: begin syntax_valid = 0; coeff_valid = luma_coded; end
            CB_LEVELS: begin
                syntax_valid = 0;
                coeff_valid = child_cb;
            end
            CR_LEVELS: begin
                syntax_valid = 0;
                coeff_valid = child_cr;
            end
            END_CTU: begin syntax_kind = 2; syntax_value = final_ctu[emit_bank]; end
            FINISH: begin syntax_kind = 3; syntax_value = 1; end
            default: syntax_valid = 0;
        endcase
    end

    always_comb begin
        fetch_levels = 0;
        fetch_index = quadrant_base + {3'b0, active_subblock};
        case (state)
            LUMA_FLAG: if (syntax_done) begin
                fetch_levels = luma_coded || active_subblock == 3;
                if (!luma_coded) fetch_index = quadrant_base + 5'd4;
            end
            LUMA_LEVELS: if (coeff_done && active_subblock == 3) begin
                fetch_levels = 1;
                fetch_index = quadrant_base + 5'd4;
            end
            CB_LEVELS: if (!child_cb || coeff_done) begin
                fetch_levels = 1;
                fetch_index = quadrant_base + 5'd5;
            end
            default: begin end
        endcase
    end

    always_ff @(posedge clk) begin
        if (!picture_start && block_valid && block_ready)
            coefficient[{write_bank, store_index}] <= levels;
        if (fetch_levels)
            prefetched_levels <= coefficient[{emit_bank, fetch_index}];
    end

    hevc_residual_cabac_path #(.RESIDUAL_QP(RESIDUAL_QP)) entropy (
        .clk, .reset, .picture_start, .syntax_valid, .syntax_kind, .syntax_context, .syntax_value, .syntax_ready,
        .coeff_valid, .chroma(emit_chroma), .levels(prefetched_levels), .coeff_ready,
        .byte_valid, .byte_ready, .byte_data, .flush_last
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
        end else begin
            case (state)
                IDLE: if (picture_start) state <= WAIT_CTU;
                WAIT_CTU: if (bank_full[emit_bank]) begin
                    prefix_index <= 0;
                    active_quadrant <= 0;
                    active_subblock <= 0;
                    state <= CU_PREFIX;
                end
                CU_PREFIX: if (syntax_done) begin
                    if (prefix_index == 4) state <= ROOT_CB;
                    else prefix_index <= prefix_index + 1'b1;
                end
                ROOT_CB: if (syntax_done) state <= ROOT_CR;
                ROOT_CR: if (syntax_done) state <= root_cb ? CHILD_CB : root_cr ? CHILD_CR : LUMA_FLAG;
                CHILD_CB: if (syntax_done) state <= root_cr ? CHILD_CR : LUMA_FLAG;
                CHILD_CR: if (syntax_done) state <= LUMA_FLAG;
                LUMA_FLAG: if (syntax_done) begin
                    if (luma_coded) state <= LUMA_LEVELS;
                    else begin
                        active_subblock <= active_subblock + 1'b1;
                        state <= active_subblock == 3 ? CB_LEVELS : LUMA_FLAG;
                    end
                end
                LUMA_LEVELS: if (coeff_done) begin
                    active_subblock <= active_subblock + 1'b1;
                    state <= active_subblock == 3 ? CB_LEVELS : LUMA_FLAG;
                end
                CB_LEVELS: if (!child_cb || coeff_done) state <= CR_LEVELS;
                CR_LEVELS: if (!child_cr || coeff_done) begin
                    active_quadrant <= active_quadrant + 1'b1;
                    if (active_quadrant == 3) state <= END_CTU;
                    else state <= root_cb ? CHILD_CB : root_cr ? CHILD_CR : LUMA_FLAG;
                end
                END_CTU: if (syntax_done) state <= final_ctu[emit_bank] ? FINISH : WAIT_CTU;
                FINISH: if (syntax_done) state <= DRAIN;
                DRAIN: if (byte_ready && flush_last) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end

    always_ff @(posedge clk) begin
        if (reset || picture_start) begin
            received <= 0;
            bank_full <= 0;
            write_bank <= 0;
            emit_bank <= 0;
            collect_enabled <= !reset;
        end else begin
            if (block_valid && block_ready) begin
                coded[write_bank][store_index] <= |levels;
                if (received == 23) begin
                    bank_full[write_bank] <= 1;
                    final_ctu[write_bank] <= last_ctu;
                    write_bank <= !write_bank;
                    received <= 0;
                    collect_enabled <= !last_ctu;
                end else received <= received + 1'b1;
            end
            if (state == END_CTU && syntax_done) begin
                bank_full[emit_bank] <= 0;
                emit_bank <= !emit_bank;
            end
        end
    end
endmodule
