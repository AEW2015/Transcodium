`timescale 1ns/1ps
// Prototype control for one early raw copy followed by its encoded result.
// All inputs are synchronous to clk; descriptor/release CDC is external.
// Posted-write fences and reader status are BOTH required for raw release.
module cam5_overlap_control #(parameter int RAW_BYTES=3133440,
 parameter logic [63:0] SOURCE0=64'h84000000, SOURCE1=64'h84c00000)(
 input logic clk, reset, quiesce, requester_abandoned, result_store_idle,
 input logic job_valid, job_slot, input logic [63:0] job_destination,
 input logic [31:0] job_capacity,
 input logic raw_desc_valid, raw_desc_slot, output logic raw_desc_ready,
 input logic [63:0] raw_desc_base, raw_desc_frame_id,
 output logic raw_release_valid, raw_release_slot, raw_release_good,
 output logic [63:0] raw_release_frame_id, input logic raw_release_ready,
 output logic raw_cmd_valid, input logic raw_cmd_ready,
 output logic [63:0] raw_cmd_base, raw_cmd_id, output logic raw_abort,
 input logic raw_data_valid, raw_data_last, input logic [255:0] raw_data,
 input logic [31:0] raw_data_keep, input logic [63:0] raw_data_id,
 output logic raw_data_ready,
 input logic raw_cancel_valid, output logic raw_cancel_ack,
 input logic raw_status_valid, raw_status_good, input logic [63:0] raw_status_id,
 output logic raw_status_ready,
 input logic output_valid, output_slot, output_done_ready,
 input logic [63:0] output_destination, input logic [31:0] output_bytes,
 output logic output_ready, output_done, output_done_slot,
 output logic [7:0] output_status, output logic [31:0] output_transferred,
 output logic drain_open_valid, drain_open_slot, input logic drain_open_ready,
 output logic [31:0] drain_open_bytes,
 input logic drain_valid, drain_last, input logic [255:0] drain_data,
 input logic [31:0] drain_keep, output logic drain_ready,
 input logic drain_done, drain_done_slot, input logic [7:0] drain_status,
 output logic drain_done_ready,
 output logic tx_request_valid, tx_request_slot, input logic tx_request_ready,
 output logic [63:0] tx_request_address, output logic [31:0] tx_request_bytes,
 output logic tx_beat_valid, tx_beat_last, tx_store_failed,
 output logic [255:0] tx_beat_data, output logic [31:0] tx_beat_keep,
 input logic tx_beat_ready, tx_fence_valid, tx_fence_slot,
 input logic [7:0] tx_fence_status, input logic [31:0] tx_fence_bytes,
 output logic tx_fence_ready, output logic idle, fault
);
 typedef enum logic [3:0] {IDLE, RAW_START, RAW_REQUEST, RAW_ACTIVE, RELEASE, WAIT_RESULT,
                          ENC_OPEN, ENC_START, ENC_ACTIVE, COMPLETE} state_t;
 state_t state;
 logic [63:0] destinations[0:1]; logic [31:0] capacities[0:1]; logic [1:0] job_present;
 logic slot, raw_bad, status_seen, fence_seen, raw_completed, encoded_drained;
 logic [63:0] source_base, frame_id, destination;
 logic [31:0] capacity, encoded_bytes, raw_transferred, encoded_transferred;
 logic [7:0] encoded_error;
 wire begin_raw = state == RAW_REQUEST && !quiesce && tx_request_ready;
 wire begin_encoded = state == ENC_START && !quiesce && tx_request_ready;
 wire raw_status_fire = raw_status_valid && raw_status_ready;
 wire fence_fire = tx_fence_valid && tx_fence_ready;
 assign idle = state == IDLE;
 assign raw_desc_ready = !reset && !quiesce && state == IDLE && job_present[raw_desc_slot];
 assign raw_cmd_valid = state == RAW_START && !quiesce;
 assign raw_cmd_base = source_base;
 assign raw_cmd_id = frame_id;
 assign raw_abort = state == RAW_ACTIVE && (quiesce || raw_bad ||
                    (raw_data_valid && raw_data_id != frame_id));
 assign raw_cancel_ack = raw_cancel_valid && raw_abort;
 assign raw_release_valid = state == RELEASE;
 assign raw_release_slot = slot;
 assign raw_release_frame_id = frame_id;
 assign raw_release_good = !raw_bad && !quiesce && raw_completed;
 assign raw_status_ready = state == RAW_ACTIVE;
 assign raw_data_ready = state == RAW_ACTIVE && tx_beat_ready && !quiesce && !raw_bad;
 assign output_ready = state == WAIT_RESULT && !quiesce && output_slot == slot;
 assign output_done = state == COMPLETE && !quiesce;
 assign output_done_slot = slot;
 assign output_status = raw_bad ? 8'd6 : encoded_error;
 assign output_transferred = raw_transferred + encoded_transferred;
 assign drain_open_valid = state == ENC_OPEN && !quiesce;
 assign drain_open_slot = slot;
 assign drain_open_bytes = encoded_bytes;
 assign drain_ready = state == ENC_ACTIVE && (tx_beat_ready || (tx_fence_valid && tx_fence_status != 0));
 assign drain_done_ready = state == ENC_ACTIVE && drain_done_slot == slot;
 assign tx_request_valid = (state == RAW_REQUEST || state == ENC_START) && !quiesce;
 assign tx_request_slot = slot;
 assign tx_request_address = state == RAW_REQUEST ? destination : destination + 64'(RAW_BYTES);
 assign tx_request_bytes = state == RAW_REQUEST ? 32'(RAW_BYTES) : encoded_bytes;
 assign tx_beat_valid = state == RAW_ACTIVE ? raw_data_valid : state == ENC_ACTIVE && drain_valid;
 assign tx_beat_last = state == RAW_ACTIVE ? raw_data_last : drain_last;
 assign tx_beat_data = state == RAW_ACTIVE ? raw_data : drain_data;
 assign tx_beat_keep = state == RAW_ACTIVE ? raw_data_keep : drain_keep;
 assign tx_store_failed = quiesce || (state == RAW_ACTIVE && (raw_bad ||
                              (raw_data_valid && raw_data_id != frame_id) ||
                              (raw_status_valid && (!raw_status_good || raw_status_id != frame_id)))) ||
                              (state == ENC_ACTIVE && encoded_error != 0);
 assign tx_fence_ready = state == RAW_ACTIVE || state == ENC_ACTIVE;
 always_ff @(posedge clk) begin
  if (reset) begin
   state<=IDLE; job_present<=0; fault<=0; raw_bad<=0;
  end else begin
   if (quiesce && state == IDLE) begin job_present<=0; fault<=0; end
   if (job_valid && !quiesce) begin
    destinations[job_slot]<=job_destination; capacities[job_slot]<=job_capacity; job_present[job_slot]<=1;
   end
   case(state)
    IDLE: if(raw_desc_valid && raw_desc_ready) begin
     slot<=raw_desc_slot; source_base<=raw_desc_base; frame_id<=raw_desc_frame_id;
     destination<=destinations[raw_desc_slot]; capacity<=capacities[raw_desc_slot];
     raw_bad<=0; raw_completed<=0; raw_transferred<=0; encoded_transferred<=0; encoded_error<=0;
     status_seen<=0; fence_seen<=0;
     if(raw_desc_base != (raw_desc_slot ? SOURCE1 : SOURCE0) ||
        capacities[raw_desc_slot] < RAW_BYTES || destinations[raw_desc_slot][4:0]!=0 ||
        {1'b0,destinations[raw_desc_slot]} + 65'(RAW_BYTES) > 65'h0ffffffffffffffff) begin
      raw_bad<=1; fault<=1; state<=RELEASE;
     end else state<=RAW_START;
    end
    RAW_START: if(quiesce) begin raw_bad<=1; state<=RELEASE; end
               else if(raw_cmd_valid && raw_cmd_ready) state<=RAW_REQUEST;
    RAW_REQUEST: if(quiesce) begin raw_bad<=1; fence_seen<=1; state<=RAW_ACTIVE; end
                 else if(begin_raw) state<=RAW_ACTIVE;
    RAW_ACTIVE: begin
     if(quiesce || requester_abandoned || (raw_data_valid && raw_data_id != frame_id)) raw_bad<=1;
     if(requester_abandoned) fence_seen<=1;
     if(raw_status_fire) begin
      status_seen<=1;
      if(!raw_status_good || raw_status_id != frame_id) raw_bad<=1;
     end
     if(fence_fire) begin
      fence_seen<=1; raw_transferred<=tx_fence_bytes;
      if(tx_fence_slot != slot || tx_fence_status != 0 || tx_fence_bytes != RAW_BYTES) raw_bad<=1;
     end
     if((status_seen || raw_status_fire) && (fence_seen || fence_fire)) begin
      raw_completed<=1; state<=RELEASE;
     end
    end
    RELEASE: if(raw_release_ready || quiesce) begin
     if(raw_bad) fault<=1;
     if(quiesce || raw_bad) begin job_present[slot]<=0; state<=IDLE; end
     else state<=WAIT_RESULT;
    end
    WAIT_RESULT: if(quiesce) begin job_present[slot]<=0; state<=IDLE; end
     else if(output_valid && output_ready) begin
      if(output_destination != destination || output_bytes <= RAW_BYTES || output_bytes > capacity) begin
       encoded_error<=8'd4; fault<=1; state<=COMPLETE;
      end else begin encoded_bytes<=output_bytes - RAW_BYTES; state<=ENC_OPEN; end
     end
    ENC_OPEN: if(quiesce) begin job_present[slot]<=0; state<=IDLE; end
              else if(drain_open_valid && drain_open_ready) state<=ENC_START;
    ENC_START: if(quiesce) begin job_present[slot]<=0; state<=IDLE; end
               else if(begin_encoded) begin fence_seen<=0; encoded_drained<=0; state<=ENC_ACTIVE; end
    ENC_ACTIVE: begin
     if(requester_abandoned) begin fence_seen<=1; encoded_error<=8'd5; end
     if(quiesce && result_store_idle) encoded_drained<=1;
     if(drain_done && drain_done_ready) begin encoded_drained<=1; if(drain_status!=0) encoded_error<=8'd6; end
     if(fence_fire) begin
      fence_seen<=1; encoded_transferred<=tx_fence_bytes;
      if(tx_fence_slot!=slot || tx_fence_status!=0 || tx_fence_bytes!=encoded_bytes) encoded_error<=8'd5;
     end
     if((encoded_drained || (drain_done && drain_done_ready)) && (fence_seen || fence_fire)) state<=COMPLETE;
    end
    COMPLETE: if(quiesce || output_done_ready) begin job_present[slot]<=0; state<=IDLE; end
    default: state<=IDLE;
   endcase
  end
 end
endmodule
