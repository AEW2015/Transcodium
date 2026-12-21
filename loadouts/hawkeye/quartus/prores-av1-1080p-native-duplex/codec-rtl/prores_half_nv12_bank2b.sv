// Assemble fused 1080p NV12 columns into aligned, full Bank 2B AXI writes.
// One writer owns the unpublished destination for an entire frame. A phase
// owner may stop new frames at any time and waits for quiesced before switching.
module prores_half_nv12_bank2b #(
    parameter int ADDR_BITS = 33
) (
    input  logic clk, rst, quiesce,
    output logic quiesced,
    input  logic start_valid,
    output logic start_ready,
    input  logic [ADDR_BITS-1:0] surface_base,
    input  logic write_valid,
    output logic write_ready,
    input  logic [23:0] write_offset,
    input  logic [3:0] write_count,
    input  logic [31:0] write_data,
    input  logic [2:0] write_row,
    input  logic decode_done_valid,
    output logic decode_done_ready,
    input  logic [4:0] decode_status,
    output logic done_valid, surface_valid,
    input  logic done_ready,
    output logic [7:0] done_status,
    output logic [ADDR_BITS-1:0] published_base,

    output logic awvalid,
    input  logic awready,
    output logic [ADDR_BITS-1:0] awaddr,
    output logic wvalid,
    input  logic wready,
    output logic [255:0] wdata,
    output logic [31:0] wstrb,
    input  logic bvalid,
    output logic bready,
    input  logic [1:0] bresp,
    input  logic [6:0] bid
);
    localparam int UV_BASE = 1920*1080, FRAME_BYTES = UV_BASE*3/2, LINES = FRAME_BYTES/32;
    localparam logic [7:0] ADDRESS_FAULT = 8'hf1, RESPONSE_FAULT = 8'hf2, INCOMPLETE = 8'hf3;
    localparam int LINE_BITS = 17;
    localparam int CREDITS = 8;
    typedef enum logic [1:0] {IDLE, FILL, DRAIN, REPORT} state_t;
    state_t state;

    logic [ADDR_BITS-1:0] base;
    logic [7:0] fault;
    logic [23:0] sampled_bytes;
    logic [LINE_BITS-1:0] retired_lines;
    logic [3:0] pending_b;
    logic sending, aw_sent, w_sent;
    logic launch, stage_valid, stage_advance, stage_record, stage_bad, decode_finished;
    logic [3:0] completed_valid, stage_collision, stage_blocked;
    logic [LINE_BITS-1:0] completed_line [4];
    logic [255:0] completed_data [4];
    logic selected_valid, issue, pair_sent, response, bad_response, abort_frame;
    logic [1:0] selected;

    logic input_uv, input_legal;
    logic [ADDR_BITS:0] surface_end;
    assign input_uv = write_offset >= 24'(UV_BASE);
    assign input_legal = input_uv ? write_count == 2 && write_row[0] == 0 &&
                         {1'b0,write_offset} + 25'd1920 < 25'(FRAME_BYTES) :
                         write_count == 4 && write_row[1:0] == 0 &&
                         {1'b0,write_offset} + 25'd5760 < 25'(UV_BASE);
    assign surface_end = {1'b0,surface_base} + (ADDR_BITS+1)'(FRAME_BYTES);

    typedef struct packed {
        logic legal, uv;
        logic [2:0] row;
        logic [4:0] lane;
        logic [LINE_BITS-1:0] line;
        logic [31:0] data;
    } column_t;
    column_t incoming, held_column, selected_column;
    logic held_valid, accept_column, transfer_column;
    assign incoming = {input_legal, input_uv, write_row, write_offset[4:0],
                       LINE_BITS'(write_offset >> 5), write_data};
    assign accept_column = write_valid && write_ready;
    assign selected_column = held_valid ? held_column : incoming;
    assign transfer_column = state == FILL && (!stage_valid || stage_advance) &&
                             (held_valid || accept_column);

    logic stage_legal, stage_uv;
    logic [2:0] stage_row;
    logic [4:0] stage_lane;
    logic [LINE_BITS-1:0] stage_line;
    logic [31:0] stage_data;
    logic [31:0] lane_mask;

    assign start_ready = !rst && !quiesce && state == IDLE;
    assign launch = start_valid && start_ready;
    assign quiesced = !rst && state == IDLE;
    assign decode_done_ready = !rst && state == FILL && !stage_valid && !held_valid;
    assign decode_finished = decode_done_valid && decode_done_ready;
    // A blocked row can retain one already accepted column. Upstream readiness
    // depends only on registered occupancy, independent of row tags and masks.
    assign write_ready = !rst && state == FILL && !held_valid && !decode_done_valid;
    assign done_valid = !rst && state == REPORT;
    assign surface_valid = done_valid && done_status == 0;
    assign published_base = base;
    assign lane_mask = 32'd1 << stage_lane;
    assign stage_bad = !stage_legal || |stage_collision ||
                       {1'b0,sampled_bytes} + (stage_uv ? 25'd2 : 25'd4) > 25'(FRAME_BYTES);
    assign stage_advance = stage_valid && (fault != 0 || stage_bad || !(|stage_blocked));
    assign stage_record = stage_advance && !abort_frame && fault == 0;
    assign abort_frame = bad_response || (stage_advance && stage_bad) || (decode_finished && decode_status != 0);

    always_comb begin
        selected = 0;
        selected_valid = 0;
        for (int bank = 3; bank >= 0; bank--)
            if (completed_valid[bank]) begin
                selected = 2'(bank);
                selected_valid = 1;
            end
    end
    // AXI ID=0, LEN=0, SIZE=5, BURST=INCR and WLAST=1 are fixed by the shell.
    // Reserve one B credit before exposing either independent request channel.
    assign issue = !rst && !sending && pending_b < 4'(CREDITS) && selected_valid
                   && !abort_frame && fault == 0 && (state == FILL || state == DRAIN);
    assign awvalid = !rst && sending && !aw_sent;
    assign wvalid = !rst && sending && !w_sent;
    assign wstrb = '1;
    assign pair_sent = sending && (aw_sent || awready) && (w_sent || wready);
    assign bready = !rst && pending_b != 0;
    assign response = bvalid && bready;
    assign bad_response = response && (bresp != 0 || bid != 0);

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
            stage_valid <= 0;
            held_valid <= 0;
            sending <= 0;
            pending_b <= 0;
        end else begin
            case (state)
                IDLE: if (launch) begin
                    base <= surface_base;
                    fault <= (surface_base[4:0] != 0 || surface_end > ((ADDR_BITS+1)'(1) << ADDR_BITS)) ?
                             ADDRESS_FAULT : 8'd0;
                    sampled_bytes <= 0;
                    retired_lines <= 0;
                    state <= FILL;
                end
                FILL: if (decode_finished) state <= DRAIN;
                DRAIN: if (!sending && pending_b == 0 && !selected_valid) begin
                    done_status <= fault != 0 ? fault :
                                   sampled_bytes != 24'(FRAME_BYTES) || retired_lines != LINE_BITS'(LINES) ?
                                   INCOMPLETE : 8'd0;
                    state <= REPORT;
                end
                REPORT: if (done_ready) state <= IDLE;
                default: state <= IDLE;
            endcase
            if (fault == 0) begin
                if (bad_response) fault <= RESPONSE_FAULT;
                else if (stage_advance && stage_bad) fault <= ADDRESS_FAULT;
                else if (decode_finished && decode_status != 0) fault <= {3'd0,decode_status};
            end
            if (stage_advance) stage_valid <= 0;
            if (transfer_column) begin
                stage_valid <= 1;
                stage_legal <= selected_column.legal;
                stage_row <= selected_column.row;
                stage_uv <= selected_column.uv;
                stage_lane <= selected_column.lane;
                stage_line <= selected_column.line;
                stage_data <= selected_column.data;
                held_valid <= 0;
            end else if (accept_column) begin
                held_column <= incoming;
                held_valid <= 1;
            end
            if (stage_record) sampled_bytes <= sampled_bytes + (stage_uv ? 24'd2 : 24'd4);
            if (issue) begin
                awaddr <= base + ADDR_BITS'({completed_line[selected],5'd0});
                wdata <= completed_data[selected];
                sending <= 1;
                aw_sent <= 0;
                w_sent <= 0;
            end else if (sending) begin
                if (awready) aw_sent <= 1;
                if (wready) w_sent <= 1;
                if (pair_sent) sending <= 0;
            end
            if (response) retired_lines <= retired_lines + 1'b1;
            case ({pair_sent,response})
                2'b10: pending_b <= pending_b + 1'b1;
                2'b01: pending_b <= pending_b - 1'b1;
                default: ;
            endcase
        end
    end

    for (genvar bank = 0; bank < 4; bank++) begin : rows
        // A token affects distinct rows modulo four. A scaled slice can
        // cover up to three line columns. Check each complete line address
        // against the order for its row group before posting it to DDR.
        logic [31:0] mask [16];
        logic [LINE_BITS-1:0] tag [16];
        logic [255:0] data [16];
        logic [LINE_BITS-1:0] expected_line [3];
        logic [5:0] line_column [3];
        logic [1:0] sample;
        logic [1:0] row_group;
        logic [3:0] slot;
        logic [LINE_BITS-1:0] address;
        logic enabled, full;
        logic [31:0] next_mask;
        logic [255:0] merged;
        assign sample = 2'(bank) - stage_row[1:0];
        assign enabled = !stage_uv || sample < 2;
        assign row_group = stage_uv ? 2'd2 : {1'b0,stage_row[2]};
        assign slot = {row_group,stage_line[1:0]};
        assign address = stage_line + LINE_BITS'(60)*LINE_BITS'(sample);
        assign next_mask = mask[slot] | lane_mask;
        assign full = &next_mask;
        assign stage_collision[bank] = enabled &&
                 ((mask[slot] != 0 && tag[slot] != address) || |(mask[slot] & lane_mask) ||
                  (full && expected_line[row_group] != address));
        assign stage_blocked[bank] = enabled && full && completed_valid[bank];
        always_comb begin
            merged = data[slot];
            merged[stage_lane*8+:8] = stage_data[sample*8+:8];
        end
        always_ff @(posedge clk) begin
            if (rst || launch) begin
                completed_valid[bank] <= 0;
                for (int i=0; i<16; i++) mask[i] <= 0;
                expected_line[0] <= LINE_BITS'(bank*60);
                expected_line[1] <= LINE_BITS'((bank+4)*60);
                expected_line[2] <= LINE_BITS'(UV_BASE/32 + bank*60);
                for (int i=0; i<3; i++) line_column[i] <= 0;
            end else if (abort_frame) begin
                completed_valid[bank] <= 0;
            end else begin
                if (issue && selected == 2'(bank)) completed_valid[bank] <= 0;
                if (stage_record && enabled) begin
                    mask[slot] <= full ? 32'd0 : next_mask;
                    tag[slot] <= address;
                    data[slot][stage_lane*8+:8] <= stage_data[sample*8+:8];
                    if (full) begin
                        completed_line[bank] <= address;
                        completed_data[bank] <= merged;
                        completed_valid[bank] <= 1;
                        if (line_column[row_group] == 6'd59) begin
                            line_column[row_group] <= 0;
                            expected_line[row_group] <= address + (stage_uv ? LINE_BITS'(3*60+1) : LINE_BITS'(7*60+1));
                        end else begin
                            line_column[row_group] <= line_column[row_group] + 1'b1;
                            expected_line[row_group] <= address + 1'b1;
                        end
                    end
                end
            end
        end
    end
endmodule
