// Assemble fused 1080p NV12 columns into aligned, full Bank 2B AXI writes.
// One writer owns the unpublished destination for an entire frame. A phase
// owner may stop new frames at any time and waits for quiesced before switching.
module p4v2_prores_half_nv12_bank2b #(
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

    logic ingress_ready, ingress_valid, ingress_take, ingress_empty, collecting;
    logic [23:0] ingress_offset;
    logic [3:0] ingress_count;
    logic [31:0] ingress_data;
    logic [2:0] ingress_row;
    logic input_uv, input_legal;
    assign collecting = !rst && state == FILL && !decode_done_valid;
    assign ingress_take = !rst && state == FILL && (!stage_valid || stage_advance);
    // The registered free space is the only backpressure from the row writer
    // to the upstream scaler. A pending decode completion waits for both stages.
    hawkeye_pr_read_buffer #(.WIDTH(63), .PARITY_STORAGE(1'b1)) write_ingress (
        .clk, .reset_n(!rst), .input_valid(write_valid && collecting), .input_ready(ingress_ready),
        .input_payload({write_offset, write_count, write_data, write_row}),
        .output_valid(ingress_valid), .output_ready(ingress_take),
        .output_payload({ingress_offset, ingress_count, ingress_data, ingress_row}), .empty(ingress_empty)
    );
    logic [ADDR_BITS:0] surface_end;
    assign input_uv = ingress_offset >= 24'(UV_BASE);
    assign input_legal = input_uv ? ingress_count == 2 && ingress_row[0] == 0 &&
                         {1'b0,ingress_offset} + 25'd1920 < 25'(FRAME_BYTES) :
                         ingress_count == 4 && ingress_row[1:0] == 0 &&
                         {1'b0,ingress_offset} + 25'd5760 < 25'(UV_BASE);
    assign surface_end = {1'b0,surface_base} + (ADDR_BITS+1)'(FRAME_BYTES);

    logic stage_legal, stage_uv;
    logic [2:0] stage_row;
    logic [4:0] stage_lane;
    // Two luma row groups and one UV group each use four line slots.
    logic [11:0] stage_slots;
    logic [1:0] ingress_group;
    assign ingress_group = input_uv ? 2'd2 : {1'b0, ingress_row[2]};
    logic [31:0] stage_data;
    logic [31:0] lane_mask;

    assign start_ready = !rst && !quiesce && state == IDLE;
    assign launch = start_valid && start_ready;
    assign quiesced = !rst && state == IDLE;
    assign decode_done_ready = !rst && state == FILL && ingress_empty && !stage_valid;
    assign decode_finished = decode_done_valid && decode_done_ready;
    assign write_ready = collecting && ingress_ready;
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
            if (ingress_valid && ingress_take) begin
                stage_valid <= 1;
                stage_legal <= input_legal;
                stage_row <= ingress_row;
                stage_uv <= input_uv;
                stage_lane <= ingress_offset[4:0];
                stage_slots <= 12'd1 << {ingress_group, ingress_offset[6:5]};
                stage_data <= ingress_data;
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
        logic [31:0] mask [12];
        logic [LINE_BITS-1:0] tag [12];
        logic [255:0] data [12];
        logic [LINE_BITS-1:0] expected_line [3];
        logic [5:0] line_column [3];
        logic [1:0] sample, ingress_sample;
        logic [1:0] row_group;
        logic [LINE_BITS-1:0] address;
        logic enabled, full;
        logic [31:0] active_mask, next_mask;
        logic [LINE_BITS-1:0] active_tag;
        logic [255:0] merged;
        logic [7:0] sample_byte;
        assign sample = 2'(bank) - stage_row[1:0];
        assign ingress_sample = 2'(bank) - ingress_row[1:0];
        assign enabled = !stage_uv || sample < 2;
        assign row_group = stage_uv ? 2'd2 : {1'b0,stage_row[2]};
        assign sample_byte = stage_data[sample*8+:8];
        // Register the full address on the same acceptance as the slot select.
        always_ff @(posedge clk)
            if (ingress_valid && ingress_take)
                address <= LINE_BITS'(ingress_offset >> 5) + LINE_BITS'(60)*LINE_BITS'(ingress_sample);
        assign next_mask = active_mask | lane_mask;
        assign full = &next_mask;
        assign stage_collision[bank] = enabled &&
                 ((active_mask != 0 && active_tag != address) || |(active_mask & lane_mask) ||
                  (full && expected_line[row_group] != address));
        assign stage_blocked[bank] = enabled && full && completed_valid[bank];
        always_comb begin
            active_mask = '0;
            active_tag = '0;
            merged = '0;
            for (int slot = 0; slot < 12; slot++) begin
                active_mask |= mask[slot] & {32{stage_slots[slot]}};
                active_tag |= tag[slot] & {LINE_BITS{stage_slots[slot]}};
                merged |= data[slot] & {256{stage_slots[slot]}};
            end
            merged[stage_lane*8+:8] = sample_byte;
        end
        always_ff @(posedge clk) begin
            if (rst || launch) begin
                completed_valid[bank] <= 0;
                for (int i=0; i<12; i++) mask[i] <= 0;
                expected_line[0] <= LINE_BITS'(bank*60);
                expected_line[1] <= LINE_BITS'((bank+4)*60);
                expected_line[2] <= LINE_BITS'(UV_BASE/32 + bank*60);
                for (int i=0; i<3; i++) line_column[i] <= 0;
            end else if (abort_frame) begin
                completed_valid[bank] <= 0;
            end else begin
                if (issue && selected == 2'(bank)) completed_valid[bank] <= 0;
                if (stage_record && enabled) begin
                    for (int slot = 0; slot < 12; slot++) begin
                        if (stage_slots[slot]) begin
                            mask[slot] <= full ? 32'd0 : next_mask;
                            tag[slot] <= address;
                            data[slot][stage_lane*8+:8] <= sample_byte;
                        end
                    end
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
