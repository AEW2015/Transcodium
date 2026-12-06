// Assemble native UHD NV12 columns into aligned, full Bank 2B AXI writes.
// One writer owns the unpublished destination for an entire frame. A phase
// owner may stop new frames at any time and waits for quiesced before switching.
module prores_nv12_bank2b #(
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
    input  logic [63:0] write_data,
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
    localparam int UV_BASE = 3840*2160, FRAME_BYTES = UV_BASE*3/2, LINES = FRAME_BYTES/32;
    localparam logic [7:0] ADDRESS_FAULT = 8'hf1, RESPONSE_FAULT = 8'hf2, INCOMPLETE = 8'hf3;
    localparam int LINE_BITS = 19;
    localparam int CREDITS = 8;
    typedef enum logic [1:0] {IDLE, FILL, DRAIN, REPORT} state_t;
    state_t state;

    logic [ADDR_BITS-1:0] base;
    logic [7:0] fault;
    logic [23:0] sampled_bytes;
    logic [LINE_BITS-1:0] retired_lines;
    logic [3:0] pending_b;
    logic sending, aw_sent, w_sent;
    logic launch, stage_valid, stage_checked, stage_validate, stage_advance, stage_record, stage_bad, decode_finished;
    logic [7:0] completed_valid, stage_collision, stage_blocked;
    logic [LINE_BITS-1:0] completed_line [8];
    logic [255:0] completed_data [8];
    logic selected_valid, issue, pair_sent, response, bad_response, abort_frame;
    logic [2:0] selected;

    logic [3:0] input_row;
    logic [5:0] digit_sum;
    logic [3:0] remainder;
    logic input_uv, input_legal;
    logic [ADDR_BITS:0] surface_end;
    // If n=15*q+r, q modulo 16 is r minus the low nibble of n. The sum
    // of n's nibbles gives n modulo 15. One row is 15*256 bytes.
    assign digit_sum = {2'd0,write_offset[23:20]} + {2'd0,write_offset[19:16]}
                     + {2'd0,write_offset[15:12]} + {2'd0,write_offset[11:8]};
    assign remainder = digit_sum == 6'd60 ? 4'd0 : digit_sum >= 6'd45 ? 4'(digit_sum - 6'd45)
                     : digit_sum >= 6'd30 ? 4'(digit_sum - 6'd30)
                     : digit_sum >= 6'd15 ? 4'(digit_sum - 6'd15) : digit_sum[3:0];
    assign input_row = remainder - write_offset[11:8];
    assign input_uv = write_offset >= 24'(UV_BASE);
    assign input_legal = input_uv ? write_count == 4 && input_row[1:0] == 0 &&
                         {1'b0,write_offset} + 25'(3*3840) < 25'(FRAME_BYTES) :
                         write_count == 8 && input_row[2:0] == 0 &&
                         {1'b0,write_offset} + 25'(7*3840) < 25'(UV_BASE);
    assign surface_end = {1'b0,surface_base} + (ADDR_BITS+1)'(FRAME_BYTES);

    logic stage_legal, stage_uv;
    logic [2:0] stage_row;
    logic [1:0] stage_group;
    logic [4:0] stage_lane, stage_slot;
    logic [LINE_BITS-1:0] stage_line;
    logic [63:0] stage_data;
    logic [31:0] lane_mask;

    assign start_ready = !rst && !quiesce && state == IDLE;
    assign launch = start_valid && start_ready;
    assign quiesced = !rst && state == IDLE;
    assign decode_done_ready = !rst && state == FILL && !stage_valid;
    assign decode_finished = decode_done_valid && decode_done_ready;
    assign write_ready = !rst && state == FILL && (!stage_valid || stage_advance) && !decode_done_valid;
    assign done_valid = !rst && state == REPORT;
    assign surface_valid = done_valid && done_status == 0;
    assign published_base = base;
    assign lane_mask = 32'd1 << stage_lane;
    assign stage_validate = stage_valid && !stage_checked;
    assign stage_advance = stage_valid && stage_checked && (fault != 0 || stage_bad || !(|stage_blocked));
    assign stage_record = stage_advance && !abort_frame && fault == 0;
    assign abort_frame = bad_response || (stage_advance && stage_bad) || (decode_finished && decode_status != 0);

    always_comb begin
        selected = 0;
        selected_valid = 0;
        for (int bank = 7; bank >= 0; bank--)
            if (completed_valid[bank]) begin
                selected = 3'(bank);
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
            stage_checked <= 0;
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
            // Freeze the row checks before their result can reach the frame
            // abort and the write enables across all eight cache banks.
            if (stage_validate) begin
                stage_checked <= 1;
                stage_bad <= !stage_legal || |stage_collision ||
                             {1'b0,sampled_bytes} + (stage_uv ? 25'd4 : 25'd8) > 25'(FRAME_BYTES);
            end
            if (stage_advance) begin
                stage_valid <= 0;
                stage_checked <= 0;
            end
            if (write_valid && write_ready) begin
                stage_valid <= 1;
                stage_legal <= input_legal;
                stage_row <= input_row[2:0];
                stage_group <= input_uv ? 2'd2 : {1'b0,input_row[3]};
                stage_slot <= {input_uv ? 2'd2 : {1'b0,input_row[3]},write_offset[7:5]};
                stage_uv <= input_uv;
                stage_lane <= write_offset[4:0];
                stage_line <= write_offset[23:5];
                stage_data <= write_data;
            end
            if (stage_record) sampled_bytes <= sampled_bytes + (stage_uv ? 24'd4 : 24'd8);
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

    for (genvar bank = 0; bank < 8; bank++) begin : rows
        // Every input affects distinct rows modulo eight. Cache the partial
        // 32-byte lines for lower/upper Y rows and the interleaved UV rows.
        // A slice spans at most five adjacent line columns, so its unfinished
        // lines cannot alias in eight columns. The full tag checks the claim.
        logic [31:0] mask [32];
        logic [LINE_BITS-1:0] tag [32];
        logic [255:0] data [32];
        logic [LINE_BITS-1:0] expected_line [3];
        logic [6:0] line_column [3];
        logic [2:0] sample;
        logic [LINE_BITS-1:0] address, checked_address;
        logic enabled, full, checked_enabled, checked_full;
        logic [31:0] next_mask, checked_mask;
        logic [7:0] checked_byte;
        logic [255:0] merged;
        assign sample = 3'(bank) - stage_row;
        assign enabled = !stage_uv || sample < 4;
        assign address = stage_line + LINE_BITS'(120)*LINE_BITS'(sample);
        assign next_mask = mask[stage_slot] | lane_mask;
        assign full = &next_mask;
        assign stage_collision[bank] = enabled &&
                 ((mask[stage_slot] != 0 && tag[stage_slot] != address) || |(mask[stage_slot] & lane_mask) ||
                  (full && expected_line[stage_group] != address));
        // Completion credits can clear while a checked column is stalled.
        // Use the live occupancy with the validated row geometry.
        assign stage_blocked[bank] = checked_enabled && checked_full && completed_valid[bank];
        always_comb begin
            merged = data[stage_slot];
            merged[stage_lane*8+:8] = checked_byte;
        end
        always_ff @(posedge clk) begin
            if (stage_validate) begin
                checked_enabled <= enabled;
                checked_full <= full;
                checked_address <= address;
                checked_mask <= next_mask;
                checked_byte <= stage_data[sample*8+:8];
            end
        end
        always_ff @(posedge clk) begin
            if (rst || launch) begin
                completed_valid[bank] <= 0;
                for (int i=0; i<32; i++) mask[i] <= 0;
                expected_line[0] <= LINE_BITS'(bank*120);
                expected_line[1] <= LINE_BITS'((bank+8)*120);
                expected_line[2] <= LINE_BITS'(UV_BASE/32 + bank*120);
                for (int i=0; i<3; i++) line_column[i] <= 0;
            end else if (abort_frame) begin
                completed_valid[bank] <= 0;
            end else begin
                if (issue && selected == 3'(bank)) completed_valid[bank] <= 0;
                if (stage_record && checked_enabled) begin
                    mask[stage_slot] <= checked_full ? 32'd0 : checked_mask;
                    tag[stage_slot] <= checked_address;
                    data[stage_slot] <= merged;
                    if (checked_full) begin
                        completed_line[bank] <= checked_address;
                        completed_data[bank] <= merged;
                        completed_valid[bank] <= 1;
                        if (line_column[stage_group] == 7'd119) begin
                            line_column[stage_group] <= 0;
                            expected_line[stage_group] <= checked_address + (stage_uv ? LINE_BITS'(7*120+1) : LINE_BITS'(15*120+1));
                        end else begin
                            line_column[stage_group] <= line_column[stage_group] + 1'b1;
                            expected_line[stage_group] <= checked_address + 1'b1;
                        end
                    end
                end
            end
        end
    end
endmodule
