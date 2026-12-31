// Encode queued 16x16 intra CTUs. Force the 16→8→4 transform tree in the SPS.
// Planar 4:2:0 gives four luma TUs and two chroma TUs per quadrant.
module p4v2_hevc_residual_ctu_entropy #(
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
    // Retain each CTU until the ordered END_CTU handshake. Read the
    // corresponding metadata once, keeping the queue index out of
    // the per-bin flag path. Both pointers wrap only at the memory depth.
    localparam int BANK_BITS = 5;
    localparam int BANKS = 1 << BANK_BITS;
    (* ramstyle = "M20K" *) logic [256:0] coefficient [32*BANKS];
    // First X is true when the final diagonal nonzero has X > 0. Store
    // that decision with its original block to avoid a wide path from
    // the coefficient read port to CABAC. nz indexes raster positions.
    wire [15:0] nz;
    for (genvar p=0; p<16; p++) assign nz[p] = |levels[p*16 +: 16];
    wire store_x = (|nz[15:13]) || (|nz[11:9]) || nz[7] || nz[6] || nz[3] ||
                   (!nz[12] && (nz[2] || nz[5] || (!nz[8] && nz[1])));
    logic prefetched_x;
    logic [255:0] prefetched_levels;
    logic fetch_levels;
    logic [4:0] fetch_index;
    logic [24:0] meta [BANKS];
    logic [23:0] coded, collected, next_collected;
    logic [BANK_BITS-1:0] write_bank, emit_bank;
    logic [BANK_BITS:0] occupied;
    logic collect_enabled, final_ctu;
    wire full = occupied[BANK_BITS];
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
    assign root_cb = coded[4] || coded[10] || coded[16] || coded[22];
    assign root_cr = coded[5] || coded[11] || coded[17] || coded[23];
    assign child_cb = coded[quadrant_base + 5'd4];
    assign child_cr = coded[quadrant_base + 5'd5];
    assign luma_coded = coded[quadrant_base + {3'b0, active_subblock}];
    assign emit_chroma = state == CB_LEVELS || state == CR_LEVELS;
    assign block_ready = !reset && collect_enabled && !full;
    wire commit_ctu = block_valid && block_ready && received == 23;
    wire release_ctu = state == END_CTU && syntax_done;
    always_comb begin
        next_collected = collected;
        next_collected[store_index] = |levels;
    end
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
                // The two adjacent bypass bins are the DC index 10.
                // The existing packed-bypass writer splits at a byte boundary.
                2: begin syntax_kind = 1; syntax_value = 1; syntax_context = 6'd1; end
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
            END_CTU: begin syntax_kind = 2; syntax_value = final_ctu; end
            FINISH: begin syntax_kind = 3; syntax_value = 1; end
            default: syntax_valid = 0;
        endcase
    end

    always_comb begin
        fetch_levels = 0;
        fetch_index = quadrant_base + {3'b0, active_subblock};
        case (state)
            LUMA_FLAG: if (syntax_done) begin
                fetch_levels = luma_coded || (active_subblock == 3 && (child_cb || child_cr));
                if (!luma_coded) fetch_index = quadrant_base + (child_cb ? 5'd4 : 5'd5);
            end
            LUMA_LEVELS: if (coeff_done && active_subblock == 3) begin
                fetch_levels = child_cb || child_cr;
                fetch_index = quadrant_base + (child_cb ? 5'd4 : 5'd5);
            end
            CB_LEVELS: if (child_cr && coeff_done) begin
                fetch_levels = 1;
                fetch_index = quadrant_base + 5'd5;
            end
            default: begin end
        endcase
    end

    always_ff @(posedge clk) begin
        if (!picture_start && block_valid && block_ready)
            coefficient[{write_bank, store_index}] <= {store_x, levels};
        if (fetch_levels)
            {prefetched_x, prefetched_levels} <= coefficient[{emit_bank, fetch_index}];
    end

    p4v2_hevc_residual_cabac_path #(.RESIDUAL_QP(RESIDUAL_QP), .PREISSUE_X(1)) entropy (
        .clk, .reset, .picture_start, .syntax_valid, .syntax_kind, .syntax_context, .syntax_value, .syntax_ready,
        .coeff_valid, .chroma(emit_chroma), .levels(prefetched_levels), .coeff_first_x(prefetched_x), .coeff_ready,
        .byte_valid, .byte_ready, .byte_data, .flush_last
    );

    wire luma_complete = (state == LUMA_FLAG && syntax_done && !luma_coded) ||
                         (state == LUMA_LEVELS && coeff_done);
    wire quadrant_complete = (luma_complete && active_subblock == 3 && !child_cb && !child_cr) ||
                             (state == CB_LEVELS && coeff_done && !child_cr) ||
                             (state == CR_LEVELS && coeff_done);
    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
        end else begin
            case (state)
                IDLE: if (picture_start) state <= WAIT_CTU;
                WAIT_CTU: if (occupied != 0) begin
                    {final_ctu, coded} <= meta[emit_bank];
                    prefix_index <= 0;
                    active_quadrant <= 0;
                    active_subblock <= 0;
                    state <= CU_PREFIX;
                end
                CU_PREFIX: if (syntax_done) begin
                    if (prefix_index == 4) state <= ROOT_CB;
                    else if (prefix_index == 2) prefix_index <= 4;
                    else prefix_index <= prefix_index + 1'b1;
                end
                ROOT_CB: if (syntax_done) state <= ROOT_CR;
                ROOT_CR: if (syntax_done) state <= root_cb ? CHILD_CB : root_cr ? CHILD_CR : LUMA_FLAG;
                CHILD_CB: if (syntax_done) state <= root_cr ? CHILD_CR : LUMA_FLAG;
                CHILD_CR: if (syntax_done) state <= LUMA_FLAG;
                LUMA_FLAG: if (syntax_done && luma_coded) state <= LUMA_LEVELS;
                CB_LEVELS: if (coeff_done && child_cr) state <= CR_LEVELS;
                END_CTU: if (syntax_done) state <= final_ctu ? FINISH : WAIT_CTU;
                FINISH: if (syntax_done) state <= DRAIN;
                DRAIN: if (byte_ready && flush_last) state <= IDLE;
                LUMA_LEVELS, CR_LEVELS: ;
                default: state <= IDLE;
            endcase
            if (luma_complete) begin
                active_subblock <= active_subblock + 1'b1;
                if (active_subblock != 3) state <= LUMA_FLAG;
                else if (child_cb) state <= CB_LEVELS;
                else if (child_cr) state <= CR_LEVELS;
            end
            if (quadrant_complete) begin
                active_quadrant <= active_quadrant + 1'b1;
                if (active_quadrant == 3) state <= END_CTU;
                else state <= root_cb ? CHILD_CB : root_cr ? CHILD_CR : LUMA_FLAG;
            end
        end
    end

    always_ff @(posedge clk) begin
        if (reset || picture_start) begin
            received <= 0;
            occupied <= 0;
            write_bank <= 0;
            emit_bank <= 0;
            collect_enabled <= !reset;
        end else begin
            if (block_valid && block_ready) begin
                collected <= next_collected;
                if (received == 23) begin
                    meta[write_bank] <= {last_ctu, next_collected};
                    write_bank <= write_bank + 1'b1;
                    received <= 0;
                    collect_enabled <= !last_ctu;
                end else received <= received + 1'b1;
            end
            if (release_ctu) emit_bank <= emit_bank + 1'b1;
            case ({commit_ctu, release_ctu})
                2'b10: occupied <= occupied + 1'b1;
                2'b01: occupied <= occupied - 1'b1;
                default: ;
            endcase
`ifndef SYNTHESIS
            assert(int'(occupied) <= BANKS);
            if (release_ctu || fetch_levels) assert(occupied != 0);
            if (block_ready && block_valid && fetch_levels) assert(write_bank != emit_bank);
            if (commit_ctu) assert(!full);
`endif
        end
    end
endmodule
