`timescale 1ns/1ps

// Dispatch buffered compressed slices to idle entropy lanes with reserved
// coefficient banks. Keep the downstream transform in submission order.
module prores_slice_scheduler #(
    parameter int LANES = 2,
    parameter int BANKS_PER_LANE = 2,
    parameter int DESC_BITS = 64,
    localparam int LANE_BITS = LANES > 1 ? $clog2(LANES) : 1,
    localparam int BANK_BITS = BANKS_PER_LANE > 1 ? $clog2(BANKS_PER_LANE) : 1
) (
    input logic clk, reset,
    input logic slice_valid,
    input logic [DESC_BITS-1:0] slice_desc,
    output logic slice_ready,

    output logic [LANES-1:0] decode_start_valid,
    input logic [LANES-1:0] decode_start_ready,
    output logic [LANES-1:0][DESC_BITS-1:0] decode_desc,
    output logic [LANES-1:0][BANK_BITS-1:0] decode_bank,
    input logic [LANES-1:0] decode_done_valid,
    input logic [LANES-1:0][1:0] decode_status,
    output logic [LANES-1:0] decode_done_ready,

    output logic transform_start_valid,
    input logic transform_start_ready,
    output logic [DESC_BITS-1:0] transform_desc,
    output logic [LANE_BITS-1:0] transform_lane,
    output logic [BANK_BITS-1:0] transform_bank,
    output logic [1:0] transform_status,
    input logic transform_release_valid,
    output logic transform_release_ready
);
    localparam int SLOTS = LANES * BANKS_PER_LANE;
    localparam int SLOT_BITS = SLOTS > 1 ? $clog2(SLOTS) : 1;
    localparam int COUNT_BITS = $clog2(SLOTS + 1);

    logic [SLOT_BITS-1:0] head, tail;
    logic [COUNT_BITS-1:0] count;
    logic [DESC_BITS-1:0] queued_desc [0:SLOTS-1];
    logic [LANE_BITS-1:0] queued_lane [0:SLOTS-1];
    logic [BANK_BITS-1:0] queued_bank [0:SLOTS-1];
    logic [1:0] queued_status [0:SLOTS-1];
    logic [SLOTS-1:0] decoded;
    logic [LANES-1:0][BANKS_PER_LANE-1:0] banks_used;
    logic [LANES-1:0] decoding;
    logic [LANES-1:0][SLOT_BITS-1:0] lane_slot;
    logic transform_active;
    logic avail;
    logic [LANE_BITS-1:0] free_lane;
    logic [BANK_BITS-1:0] free_bank;

    wire admit = slice_valid && slice_ready;
    wire release_head = transform_release_valid && transform_release_ready;
    assign slice_ready = avail && count < COUNT_BITS'(SLOTS);
    assign decode_done_ready = decoding;
    assign transform_start_valid = count != 0 && decoded[head] && !transform_active;
    assign transform_desc = queued_desc[head];
    assign transform_lane = queued_lane[head];
    assign transform_bank = queued_bank[head];
    assign transform_status = queued_status[head];
    assign transform_release_ready = transform_active;

    function automatic logic [SLOT_BITS-1:0] advance(input logic [SLOT_BITS-1:0] item);
        return item == SLOT_BITS'(SLOTS - 1) ? 0 : item + 1;
    endfunction

    always_comb begin
        avail = 0;
        free_lane = 0;
        free_bank = 0;
        for (int lane = 0; lane < LANES; lane++)
            for (int bank = 0; bank < BANKS_PER_LANE; bank++)
                if (!avail && !decoding[lane] && !decode_start_valid[lane] &&
                    !banks_used[lane][bank]) begin
                    avail = 1;
                    free_lane = LANE_BITS'(lane);
                    free_bank = BANK_BITS'(bank);
                end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            head <= 0;
            tail <= 0;
            count <= 0;
            decoded <= 0;
            banks_used <= 0;
            decoding <= 0;
            decode_start_valid <= 0;
            transform_active <= 0;
        end else begin
            if (admit) begin
                queued_desc[tail] <= slice_desc;
                queued_lane[tail] <= free_lane;
                queued_bank[tail] <= free_bank;
                decoded[tail] <= 0;
                tail <= advance(tail);
                banks_used[free_lane][free_bank] <= 1;
                decode_desc[free_lane] <= slice_desc;
                decode_bank[free_lane] <= free_bank;
                decode_start_valid[free_lane] <= 1;
                lane_slot[free_lane] <= tail;
            end
            for (int lane = 0; lane < LANES; lane++) begin
                if (decode_start_valid[lane] && decode_start_ready[lane]) begin
                    decode_start_valid[lane] <= 0;
                    decoding[lane] <= 1;
                end
                if (decode_done_valid[lane] && decode_done_ready[lane]) begin
                    decoded[lane_slot[lane]] <= 1;
                    queued_status[lane_slot[lane]] <= decode_status[lane];
                    decoding[lane] <= 0;
                end
            end
            if (transform_start_valid && transform_start_ready)
                transform_active <= 1;
            if (release_head) begin
                transform_active <= 0;
                banks_used[queued_lane[head]][queued_bank[head]] <= 0;
                decoded[head] <= 0;
                head <= advance(head);
            end
            case ({admit, release_head})
                2'b10: count <= count + 1;
                2'b01: count <= count - 1;
                default: ;
            endcase
        end
    end
endmodule
