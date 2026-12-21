// Codec-clock service for the native PCIe BAR mailbox. Each accepted request
// returns one response. The host uploads input before submit, pops completion,
// fetches the output bytes and then releases their lease.
module hawkeye_control_mailbox #(
    parameter logic [63:0] STREAM_STRIDE = 64'h4000_0000,
    parameter logic [63:0] INPUT_BYTES = 64'h0080_0000,
    parameter logic [63:0] OUTPUT_OFFSET = 64'h01000000,
    parameter logic [63:0] OUTPUT_SLOT_STRIDE = 64'h00500000,
    parameter logic [1:0] ACTIVE_STREAMS = 2'b01,
    parameter bit HOST_SLOT_MODE = 1'b0,
    parameter logic [63:0] SLOT_STRIDE = 64'h0040_0000,
    parameter logic [63:0] SLOT_INPUT_BYTES = 64'h003f_ff80
) (
    input logic clk,
    input logic reset_n,
    input logic request_valid,
    input logic boot_ready,
    input logic [31:0] boot_status, boot_detail,
    output logic request_ready,
    input logic request_write,
    input logic [7:0] request_address,
    input logic [31:0] request_data,
    output logic response_valid,
    input logic response_ready,
    output logic response_error,
    output logic [31:0] response_data,

    output logic swap_valid,
    input logic swap_ready,
    output logic [255:0] swap_base_id,
    output logic [31:0] swap_interface_version,
    output logic [31:0] swap_persona_id,
    output logic swap_image_verified,
    input logic [31:0] generation,
    input logic [31:0] running_persona_id,
    input logic [3:0] control_state,
    input logic [2:0] control_status,
    input logic [2:0] last_pr_status,
    input logic [2:0] failure_reason,
    input logic isolated,

    output logic [1:0] stream_reset_valid,
    input logic [1:0] stream_reset_ready,
    input logic [1:0] stream_reset_done,
    input logic [1:0][31:0] stream_epoch,
    output logic [1:0][$bits(hawkeye_frame_pkg::frame_command_t)-1:0] command,
    output logic [1:0] command_valid,
    input logic [1:0] command_ready,
    input logic [1:0] input_available,
    input logic [1:0][1:0] input_slot_free,
    input logic [1:0] bulk_block,
    input logic [1:0][1:0] dma_slot_block, dma_input_tainted,
    output logic [1:0][1:0] dma_input_free,
    input logic [1:0] dma_capture_claim,
    output logic dma_release_req, dma_release_bank,
    output hawkeye_frame_pkg::frame_tag_t dma_release_tag,
    input logic dma_release_accepted, dma_upload_publish,
    input logic [1:0] dma_upload_target,
    input logic [31:0] dma_upload_bytes,
    output logic [1:0] bulk_lease_valid,
    output logic [1:0][31:0] bulk_lease_length,
    input logic [1:0][$bits(hawkeye_frame_pkg::frame_completion_t)-1:0] completion,
    input logic [1:0] completion_valid,
    output logic [1:0] completion_ready,
    output logic [1:0] output_release_valid,
    output logic [1:0][$bits(hawkeye_frame_pkg::frame_tag_t)-1:0] output_release_tag,

    input logic image_start_valid,
    output logic image_start_ready,
    input logic [31:0] image_persona_id,
    output logic image_idle,
    input logic image_abort,
    output logic image_error,
    output logic image_word_valid,
    input logic image_word_ready,
    output logic [31:0] image_word_data,
    output logic image_word_last,

    output logic memory_request_valid,
    input logic memory_request_ready,
    output logic memory_request_write,
    output logic memory_request_bank,
    output logic [63:0] memory_request_address,
    output logic [31:0] memory_request_data,
    input logic memory_response_valid,
    output logic memory_response_ready,
    input logic memory_response_error,
    input logic [31:0] memory_response_data,
    output logic host_idle
);
    import hawkeye_frame_pkg::*;
    localparam int COMMAND_BITS = $bits(frame_command_t);
    localparam int COMMAND_WORDS = (COMMAND_BITS + 31) / 32;
    localparam int COMPLETION_WORDS = ($bits(frame_completion_t) + 31) / 32;
    typedef enum logic [1:0] {IDLE, ISSUE_MEMORY, WAIT_MEMORY} state_t;
    state_t state;

    logic [COMMAND_WORDS*32-1:0] descriptor_words[2];
    wire [COMPLETION_WORDS*32-1:0] completion_words[2];
    frame_completion_t completion_fields[2];
    logic [1:0] lease_valid, dma_claimed;
    logic [3:0] dma_has_packet;
    logic [3:0][31:0] dma_packet_bytes;
    wire [3:0] block_bits = dma_slot_block;
    wire [3:0] taint_bits = dma_input_tainted;
    wire [1:0][31:0] staged_input_bytes;
    logic [1:0][95:0] exact_release_tag;
    logic [1:0][2:0] exact_release_words;
    wire [1:0] leased_slot, staged_slot;
    wire [1:0][1:0] free_mask;
    logic [1:0][31:0] output_length;
    logic [63:0] address_register;
    logic image_active;
    wire bank = address_register >= STREAM_STRIDE;
    wire [63:0] bank_offset = address_register - (bank ? STREAM_STRIDE : 64'd0);
    wire [63:0] padded_output_length = ({32'd0, output_length[bank]} + 64'd3) & ~64'd3;
    wire slot = bank_offset >= SLOT_STRIDE;
    wire [63:0] input_bound_start = slot ? SLOT_STRIDE : 64'd0;
    wire [63:0] input_bound_end = input_bound_start + SLOT_INPUT_BYTES;
    wire [63:0] output_start = OUTPUT_OFFSET + ((HOST_SLOT_MODE && leased_slot[bank]) ? OUTPUT_SLOT_STRIDE : 64'd0);
    wire [63:0] output_end = output_start + padded_output_length;
    wire [1:0] bank_free = bank ? free_mask[1] : free_mask[0];
    wire [1:0] visible_inputs = HOST_SLOT_MODE ? {|free_mask[1], |free_mask[0]} : input_available;
    wire upload_free = bank_free[slot];
    wire upload_allowed = HOST_SLOT_MODE ?
        (upload_free && bank_offset >= input_bound_start && bank_offset < input_bound_end) :
        (input_available[bank] && !lease_valid[bank] && bank_offset < INPUT_BYTES);
    assign bulk_lease_valid = lease_valid;
    assign bulk_lease_length = output_length;
    wire memory_blocked = HOST_SLOT_MODE ?
        block_bits[{bank, request_write ? slot : leased_slot[bank]}] : bulk_block[bank];
    wire memory_allowed = !memory_blocked && !isolated && ACTIVE_STREAMS[bank] && address_register[1:0] == 0 &&
                          (request_write ? upload_allowed :
                                           (lease_valid[bank] && bank_offset >= output_start && bank_offset < output_end));
    wire selected_stream = request_address[0];
    wire descriptor_bank = request_address[4];
    wire [3:0] register_word = request_address[3:0];
    wire release_stream = request_address[2];
    wire [1:0] release_word = request_address[1:0];
    wire [1:0] staged_target = {selected_stream, staged_slot[selected_stream]};
    wire staged_available = HOST_SLOT_MODE ?
        !block_bits[staged_target] && !taint_bits[staged_target] &&
        (!dma_has_packet[staged_target] || dma_packet_bytes[staged_target] == staged_input_bytes[selected_stream]) :
        !bulk_block[selected_stream];
    wire release_common = request_write && lease_valid[selected_stream] && !isolated &&
        (HOST_SLOT_MODE ? (!block_bits[{selected_stream, leased_slot[selected_stream]}] &&
                          request_data == 1 && (&exact_release_words[selected_stream]) &&
                          exact_release_tag[selected_stream] == output_release_tag[selected_stream]) :
                          !bulk_block[selected_stream]);
    assign dma_release_req = HOST_SLOT_MODE && request_valid && request_ready && request_address[7:1] == 7'h32 &&
                             release_common && dma_claimed[selected_stream];
    assign dma_release_bank = selected_stream;
    assign dma_release_tag = output_release_tag[selected_stream];

    for (genvar lane = 0; lane < 2; lane++) begin : lanes
        frame_command_t staged;
        assign command[lane] = descriptor_words[lane][COMMAND_BITS-1:0];
        assign staged = command[lane];
        assign staged_slot[lane] = staged.tag.sequence_id[0];
        assign staged_input_bytes[lane] = staged.input_length;
        assign leased_slot[lane] = output_release_tag[lane][0];
        for (genvar index = 0; index < 2; index++) begin : slots
            assign dma_input_free[lane][index] = HOST_SLOT_MODE && ACTIVE_STREAMS[lane] && !isolated &&
                input_slot_free[lane][index] && !(command_valid[lane] && staged_slot[lane] == 1'(index));
            assign free_mask[lane][index] = dma_input_free[lane][index] && !dma_slot_block[lane][index];
        end
        assign completion_fields[lane] = completion[lane];
        assign completion_words[lane] = (COMPLETION_WORDS*32)'(completion[lane]);
    end

    assign host_idle = state == IDLE;
    assign request_ready = host_idle && !response_valid;
    assign memory_request_valid = state == ISSUE_MEMORY;
    assign memory_response_ready = state == WAIT_MEMORY;
    assign image_start_ready = !image_active && !image_word_valid && !image_abort;
    assign image_idle = !image_active && !image_word_valid;

    task automatic complete_descriptor_pop(input logic lane);
        frame_completion_t row;
        row = completion_fields[lane];
        if (!completion_valid[lane]) begin
            response_error <= 1;
        end else if (row.status == FRAME_OK && row.output_length != 0) begin
            if (lease_valid[lane]) begin
                response_error <= 1;
            end else begin
                output_release_tag[lane] <= row.tag;
                output_length[lane] <= row.output_length;
                lease_valid[lane] <= 1;
                dma_claimed[lane] <= 0;
                exact_release_words[lane] <= 0;
                completion_ready[lane] <= 1;
            end
        end else begin
            completion_ready[lane] <= 1;
        end
    endtask

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            state <= IDLE;
            response_valid <= 0;
            response_error <= 0;
            response_data <= 0;
            swap_valid <= 0;
            swap_base_id <= 0;
            swap_interface_version <= 0;
            swap_persona_id <= 0;
            swap_image_verified <= 0;
            stream_reset_valid <= 0;
            descriptor_words[0] <= 0;
            descriptor_words[1] <= 0;
            command_valid <= 0;
            completion_ready <= 0;
            output_release_valid <= 0;
            output_release_tag <= 0;
            output_length <= 0;
            exact_release_tag <= 0;
            exact_release_words <= 0;
            lease_valid <= 0;
            dma_claimed <= 0;
            dma_has_packet <= 0;
            dma_packet_bytes <= 0;
            image_active <= 0;
            image_error <= 0;
            image_word_valid <= 0;
            image_word_data <= 0;
            image_word_last <= 0;
            address_register <= 0;
            memory_request_write <= 0;
            memory_request_bank <= 0;
            memory_request_address <= 0;
            memory_request_data <= 0;
        end else begin
            dma_claimed <= dma_claimed | dma_capture_claim;
            if (dma_upload_publish) begin
                dma_has_packet[dma_upload_target] <= 1;
                dma_packet_bytes[dma_upload_target] <= dma_upload_bytes;
            end
            if (response_valid && response_ready)
                response_valid <= 0;
            if (swap_valid && swap_ready)
                swap_valid <= 0;
            stream_reset_valid <= stream_reset_valid & ~stream_reset_ready;
            command_valid <= command_valid & ~command_ready;
            completion_ready <= 0;
            output_release_valid <= 0;
            image_error <= 0;
            if (image_start_valid && image_start_ready)
                image_active <= 1;
            if ((image_word_valid && image_word_ready) || image_abort) begin
                image_word_valid <= 0;
                if (image_word_last || image_abort)
                    image_active <= 0;
            end

            case (state)
                IDLE: if (request_valid && request_ready) begin
                    response_valid <= 1;
                    response_data <= 0;
                    response_error <= 0;
                    if (request_address == 8'h6c || request_address == 8'h6d ||
                        request_address == 8'h6e) begin
                        response_error <= request_write;
                        if (!request_write)
                            case (request_address)
                                8'h6c: response_data <= 32'h48425331; // HBS1
                                8'h6d: response_data <= boot_status;
                                default: response_data <= boot_detail;
                            endcase
                    end else if (!boot_ready && (request_write || request_address == 8'h72)) begin
                        response_error <= 1;
                    end else if (request_address[7:3] == 5'b00010) begin
                        if (!request_write || swap_valid)
                            response_error <= 1;
                        else
                            swap_base_id[request_address[2:0]*32 +: 32] <= request_data;
                    end else if (request_address[7:5] == 3'b001 && int'(register_word) < COMMAND_WORDS) begin
                        if (!request_write || command_valid[descriptor_bank] || !ACTIVE_STREAMS[descriptor_bank])
                            response_error <= 1;
                        else
                            descriptor_words[descriptor_bank][register_word*32 +: 32] <= request_data;
                    end else if (request_address[7:5] == 3'b010 && int'(register_word) < COMPLETION_WORDS) begin
                        if (request_write || !completion_valid[descriptor_bank])
                            response_error <= 1;
                        else
                            response_data <= completion_words[descriptor_bank][register_word*32 +: 32];
                    end else if (HOST_SLOT_MODE && request_address[7:3] == 5'b01111 && release_word < 3) begin
                        if (!request_write || isolated || block_bits[{release_stream, leased_slot[release_stream]}] ||
                            !lease_valid[release_stream])
                            response_error <= 1;
                        else if (release_stream) begin
                            exact_release_tag[1][32*release_word +: 32] <= request_data;
                            exact_release_words[1][release_word] <= 1;
                        end else begin
                            exact_release_tag[0][32*release_word +: 32] <= request_data;
                            exact_release_words[0][release_word] <= 1;
                        end
                    end else begin
                        case (request_address)
                            8'h00: response_data <= 32'h48534331; // HSC1
                            8'h01: response_data <= generation;
                            8'h02: response_data <= running_persona_id;
                            8'h03: response_data <= {17'd0, failure_reason, last_pr_status, isolated,
                                                    swap_ready, control_status, control_state};
                            8'h18: if (request_write && !swap_valid) swap_interface_version <= request_data;
                                   else response_error <= 1;
                            8'h19: if (request_write && !swap_valid) swap_persona_id <= request_data;
                                   else response_error <= 1;
                            8'h1a: if (request_write && !(|bulk_block) && !swap_valid && swap_ready && request_data[0]) begin
                                       swap_image_verified <= request_data[1];
                                       swap_valid <= 1;
                                   end else response_error <= 1;
                            8'h1b, 8'h1c: if (request_write && image_active && !image_word_valid && !image_abort) begin
                                              image_word_data <= request_data;
                                              image_word_last <= request_address == 8'h1c;
                                              image_word_valid <= 1;
                                          end else response_error <= 1;
                            8'h1d: response_data <= {29'd0, image_abort, image_word_valid, image_active};
                            8'h1e: response_data <= image_persona_id;
                            8'h1f: if (request_write && image_active) image_error <= 1;
                                   else response_error <= 1;
                            8'h60, 8'h61: if (request_write && staged_available && command_ready[selected_stream] &&
                                              !command_valid[selected_stream] && ACTIVE_STREAMS[selected_stream])
                                              command_valid[selected_stream] <= 1;
                                          else response_error <= 1;
                            8'h62, 8'h63: if (request_write) complete_descriptor_pop(selected_stream);
                                          else response_error <= 1;
                            8'h64, 8'h65: if (release_common &&
                                              (!dma_claimed[selected_stream] || dma_release_accepted)) begin
                                              output_release_valid[selected_stream] <= 1;
                                              lease_valid[selected_stream] <= 0;
                                              dma_claimed[selected_stream] <= 0;
                                              exact_release_words[selected_stream] <= 0;
                                          end else response_error <= 1;
                            8'h66, 8'h67: if (request_write && !bulk_block[selected_stream] && stream_reset_ready[selected_stream] &&
                                              !lease_valid[selected_stream] && !isolated && ACTIVE_STREAMS[selected_stream])
                                              stream_reset_valid[selected_stream] <= 1;
                                          else response_error <= 1;
                            8'h68: response_data <= {16'd0, free_mask, stream_reset_done, visible_inputs, lease_valid,
                                                     completion_valid, command_valid, command_ready & ACTIVE_STREAMS};
                            8'h6b: if (HOST_SLOT_MODE && !request_write) response_data <= 32'h48530102;
                                   else response_error <= 1;
                            8'h69: response_data <= stream_epoch[0];
                            8'h6a: response_data <= stream_epoch[1];
                            8'h70: if (request_write) address_register[31:0] <= request_data;
                                   else response_data <= address_register[31:0];
                            8'h71: if (request_write) address_register[63:32] <= request_data;
                                   else response_data <= address_register[63:32];
                            8'h72: if (memory_allowed) begin
                                       response_valid <= 0;
                                       memory_request_write <= request_write;
                                       memory_request_bank <= bank;
                                       memory_request_address <= address_register;
                                       memory_request_data <= request_data;
                                       state <= ISSUE_MEMORY;
                                   end else response_error <= 1;
                            default: response_error <= 1;
                        endcase
                    end
                end
                ISSUE_MEMORY: if (memory_request_ready) state <= WAIT_MEMORY;
                WAIT_MEMORY: if (memory_response_valid) begin
                    response_valid <= 1;
                    response_error <= memory_response_error;
                    response_data <= memory_response_data;
                    if (!memory_response_error) begin
                        address_register <= address_register + 64'd4;
                        if (memory_request_write)
                            dma_has_packet[{memory_request_bank, slot}] <= 0;
                    end
                    state <= IDLE;
                end
                default: state <= IDLE;
            endcase
        end
    end
endmodule
