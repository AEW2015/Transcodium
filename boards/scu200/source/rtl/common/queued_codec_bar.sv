`timescale 1ns/1ps
// 32-bit BAR word front end for the versioned two-entry native codec queue.
// A PCIe CQ/CC decoder can translate its register accesses to this port.
module queued_codec_bar #(
    parameter int MAX_PACKET_BYTES = 196608,
    parameter int MAX_INPUT_PACKET_BYTES = MAX_PACKET_BYTES,
    parameter logic [31:0] INPUT_FOURCC = 32'd0,
    parameter bit AVC_SELFTEST = 0
) (
    input logic clk, reset,
    input logic platform_ready, codec_needs_independent,
    input logic external_reset_request, reset_ack, scheduler_quiesce,
    output logic reset_request,

    input logic mmio_valid, mmio_write,
    output logic mmio_ready,
    input logic [11:0] mmio_address,
    input logic [31:0] mmio_write_data,
    input logic [3:0] mmio_write_keep,
    output logic mmio_read_valid,
    input logic mmio_read_ready,
    output logic [31:0] mmio_read_data,

    output logic [31:0] telemetry_epoch,
    output logic telemetry_epoch_advance,
    input logic [31:0] telemetry_read_data,

    output logic submit_valid,
    input logic submit_ready,
    output logic [31:0] submit_tag, submit_bytes, submit_capacity,
    output logic [63:0] submit_pts, submit_source, submit_destination,

    input logic result_valid, result_slot,
    output logic result_ready,
    input logic [31:0] result_tag, result_bytes, result_transferred,
    input logic [63:0] result_pts,
    input logic result_key,
    input logic [7:0] result_status
);
    localparam logic [31:0] SIGNATURE = 32'h53435003;
    localparam int SQ_WORDS = 12;
    localparam int CQ_WORDS = 11;

    logic [31:0] epoch, sq_tail, dispatch_head, cq_tail, cq_head;
    logic [31:0] sq [2][SQ_WORDS], cq [2][CQ_WORDS];
    logic [31:0] cq_payload [CQ_WORDS];
    logic [1:0] cq_commit;
    logic [1:0] visible_results;
    logic [SQ_WORDS-1:0] staged [2];
    logic [63:0] now, dispatched_at [2];
    logic reset_pending, reset_counted, reset_seen, queue_error;
    logic [31:0] read_value;
    logic [31:0] avc_status, avc_bytes, avc_crc;

    if (AVC_SELFTEST) begin : avc_diagnostic
        logic started, done, passed;
        logic [31:0] encoded_bytes, encoded_crc;

        avc_pcm_selftest test (
            .clk, .reset, .start(!started), .busy(), .done, .passed,
            .encoded_bytes, .encoded_crc
        );

        // The result survives queue resets. A platform reset reruns the test.
        always_ff @(posedge clk) begin
            if (reset) begin
                started <= 0;
                avc_status <= 0;
                avc_bytes <= 0;
                avc_crc <= 0;
            end else begin
                started <= 1;
                if (done) begin
                    avc_status <= passed ? 32'd1 : 32'd2;
                    avc_bytes <= encoded_bytes;
                    avc_crc <= encoded_crc;
                end
            end
        end
    end else begin : no_avc_diagnostic
        assign avc_status = 0;
        assign avc_bytes = 0;
        assign avc_crc = 0;
    end

    wire draining = reset_request || scheduler_quiesce;
    wire running = !reset && platform_ready && !draining;
    wire credit = sq_tail - cq_head < 2;
    wire [3:0] word_index = mmio_address[5:2];
    wire sq_address = mmio_address >= 12'h040 && mmio_address < 12'h0c0;
    wire cq_address = mmio_address >= 12'h100 && mmio_address < 12'h180;
    wire sq_slot = mmio_address[7];
    wire cq_slot = mmio_address[6];
    wire sq_write = sq_address && word_index < 4'(SQ_WORDS);
    wire cq_visible = (visible_results == 2) || (visible_results == 1 && cq_slot == cq_head[0]);
    wire aligned_full_word = mmio_address[1:0] == 0 && mmio_write_keep == 4'hf;
    wire write_fire = mmio_valid && mmio_ready && mmio_write;
    wire reset_write = write_fire && mmio_address == 12'h01c && aligned_full_word && mmio_write_data[0];
    wire retire_result = running && write_fire && mmio_address == 12'h018 &&
                         aligned_full_word && visible_results != 0 && mmio_write_data == cq_head + 1;
    wire admission = credit && mmio_write_data == sq_tail + 1 && (&staged[sq_tail[0]]) &&
                     sq[sq_tail[0]][0] == sq_tail && sq[sq_tail[0]][1] == epoch &&
                     sq[sq_tail[0]][11] == 0;
    wire result_identity = result_slot == cq_tail[0] && cq_tail != dispatch_head &&
                           result_tag == sq[result_slot][2] &&
                           result_pts == {sq[result_slot][10],sq[result_slot][9]};
    wire [63:0] elapsed = now - dispatched_at[result_slot] + 1;
    wire [31:0] requested_bytes = sq[dispatch_head[0]][3];
    wire [31:0] requested_capacity = sq[dispatch_head[0]][4];
    // An aligned base plus a nonzero, at most 32-bit size can wrap only
    // in the highest 4 GiB address range. An exclusive end exactly at
    // 2**64 still leaves the final byte in range.
    function automatic logic address_span_valid(input logic [63:0] base, input logic [31:0] size);
        logic [27:0] block_sum;
        block_sum = {1'b0,base[31:5]} + {1'b0,size[31:5]};
        if (size == 0) return base != 0;
        return !((&base[63:32]) && block_sum[27] && (|{block_sum[26:0],size[4:0]}));
    endfunction
    wire descriptor_shape = (submit_source[4:0] | submit_destination[4:0] | requested_capacity[4:0]) == 0 &&
                            address_span_valid(submit_source, requested_bytes) &&
                            address_span_valid(submit_destination, requested_capacity);

    assign reset_request = reset_pending || external_reset_request;
    assign telemetry_epoch = epoch;
    assign telemetry_epoch_advance = reset_request && reset_ack && !reset_counted;
    assign mmio_ready = !reset && (!mmio_read_valid || mmio_read_ready);
    assign submit_valid = running && !queue_error && dispatch_head != sq_tail;
    assign submit_tag = sq[dispatch_head[0]][2];
    // A bad descriptor still retires in order with its caller metadata.
    // Give the scheduler a zero length so it performs no DMA for the entry.
    assign submit_bytes = descriptor_shape ? requested_bytes : 32'd0;
    assign submit_capacity = requested_capacity;
    assign submit_source = {sq[dispatch_head[0]][6],sq[dispatch_head[0]][5]};
    assign submit_destination = {sq[dispatch_head[0]][8],sq[dispatch_head[0]][7]};
    assign submit_pts = {sq[dispatch_head[0]][10],sq[dispatch_head[0]][9]};
    assign result_ready = running && !reset_write && cq_commit == 0 &&
                          visible_results < 2 && result_identity;

    // Register the accepted completion and its slot enable before driving the
    // MMIO storage. The producer can advance immediately, and the host sees
    // the completion only when the payload reaches the queue.
    always_ff @(posedge clk) begin
        if (reset) cq_commit <= 0;
        else begin
            cq_commit <= 0;
            if (result_valid && result_ready) cq_commit[result_slot] <= 1;
            if (result_valid) begin
                cq_payload[0] <= cq_tail;
                cq_payload[1] <= epoch;
                cq_payload[2] <= result_tag;
                cq_payload[3] <= {31'd0,result_key};
                cq_payload[4] <= result_bytes;
                cq_payload[5] <= {24'd0,result_status};
                cq_payload[6] <= result_pts[31:0];
                cq_payload[7] <= result_pts[63:32];
                cq_payload[8] <= elapsed[31:0];
                cq_payload[9] <= elapsed[63:32];
                cq_payload[10] <= result_transferred;
            end
        end
    end

    for (genvar slot=0; slot<2; slot++) begin : completion_storage
        always_ff @(posedge clk)
            if (cq_commit[slot]) cq[slot] <= cq_payload;
    end

    always_comb begin
        read_value = 0;
        case (mmio_address)
            12'h000: read_value = SIGNATURE;
            12'h004: read_value = 2;
            12'h008: read_value = {27'd0,queue_error,codec_needs_independent,reset_seen,draining,
                                     running && !queue_error};
            12'h00c: read_value = epoch;
            12'h010: read_value = sq_tail;
            12'h014: read_value = cq_tail;
            12'h018: read_value = cq_head;
            12'h020: read_value = 32'(MAX_PACKET_BYTES);
            // Zero retains the legacy shared input/output capacity.
            12'h024: read_value = MAX_INPUT_PACKET_BYTES == MAX_PACKET_BYTES ?
                                 32'd0 : 32'(MAX_INPUT_PACKET_BYTES);
            12'h028: read_value = INPUT_FOURCC;
            12'h180: read_value = AVC_SELFTEST ? 32'h31435641 : 32'd0;
            12'h184: read_value = avc_status;
            12'h188: read_value = avc_bytes;
            12'h18c: read_value = avc_crc;
            default: begin
                if (cq_address && mmio_address[1:0] == 0 && cq_visible && word_index < 4'(CQ_WORDS))
                    read_value = cq[cq_slot][word_index];
                else if (mmio_address >= 12'h200 && mmio_address < 12'h340)
                    read_value = telemetry_read_data;
            end
        endcase
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            mmio_read_valid <= 0;
            now <= 0;
            epoch <= 0;
            sq_tail <= 0;
            dispatch_head <= 0;
            cq_tail <= 0;
            cq_head <= 0;
            visible_results <= 0;
            staged[0] <= 0;
            staged[1] <= 0;
            reset_pending <= 0;
            reset_counted <= 0;
            reset_seen <= 0;
            queue_error <= 0;
        end else begin
            now <= now + 1;
            if (|cq_commit) cq_tail <= cq_tail + 1;
            // Track the published occupancy directly. Reading a completion
            // needs only two bits instead of a subtract of the sequence IDs.
            case ({|cq_commit,retire_result})
                2'b10: visible_results <= visible_results + 1'b1;
                2'b01: visible_results <= visible_results - 1'b1;
                default: ;
            endcase
            if (mmio_read_valid && mmio_read_ready) mmio_read_valid <= 0;
            if (mmio_valid && mmio_ready && !mmio_write) begin
                mmio_read_data <= read_value;
                mmio_read_valid <= 1;
            end

            if (!reset_request && !reset_ack) reset_counted <= 0;
            if ((reset_write || external_reset_request) && !reset_counted) begin
                reset_pending <= 1;
                reset_seen <= 0;
            end

            if (telemetry_epoch_advance) begin
                epoch <= epoch + 1;
                sq_tail <= 0;
                dispatch_head <= 0;
                cq_tail <= 0;
                cq_head <= 0;
                visible_results <= 0;
                staged[0] <= 0;
                staged[1] <= 0;
                queue_error <= 0;
                reset_pending <= 0;
                reset_counted <= 1;
                reset_seen <= 1;
            end else if (running && !reset_write) begin
                if (write_fire && sq_write && !queue_error) begin
                    if (aligned_full_word && credit && sq_slot == sq_tail[0]) begin
                        sq[sq_slot][word_index] <= mmio_write_data;
                        staged[sq_slot][word_index] <= 1;
                    end else queue_error <= 1;
                end
                if (write_fire && mmio_address == 12'h010 && !queue_error) begin
                    if (aligned_full_word && admission) begin
                        staged[sq_tail[0]] <= 0;
                        sq_tail <= sq_tail + 1;
                    end else queue_error <= 1;
                end
                if (write_fire && mmio_address == 12'h018) begin
                    if (retire_result)
                        cq_head <= cq_head + 1;
                    else queue_error <= 1;
                end

                if (submit_valid && submit_ready) begin
                    dispatched_at[dispatch_head[0]] <= now;
                    dispatch_head <= dispatch_head + 1;
                end
                if (result_valid && cq_commit == 0 && !result_identity) queue_error <= 1;
            end
        end
    end
endmodule
