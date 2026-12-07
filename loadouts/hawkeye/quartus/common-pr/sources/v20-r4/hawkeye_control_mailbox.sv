// Codec-clock service for the native PCIe BAR mailbox. Each accepted request
// returns one response. The host uploads input before submit, pops completion,
// fetches the output bytes and then releases their lease.
module hawkeye_control_mailbox #(
    parameter logic [63:0] STREAM_STRIDE = 64'h4000_0000,
    parameter logic [63:0] INPUT_BYTES = 64'h0080_0000,
    parameter logic [63:0] OUTPUT_OFFSET = 64'h00b4_0000,
    parameter logic [1:0] ACTIVE_STREAMS = 2'b01
) (
    input logic clk,
    input logic reset_n,
    input logic request_valid,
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
    logic [1:0] lease_valid;
    logic [1:0][31:0] output_length;
    logic [63:0] address_register;
    logic image_active;
    wire bank = address_register >= STREAM_STRIDE;
    wire [63:0] bank_offset = address_register - (bank ? STREAM_STRIDE : 64'd0);
    wire [63:0] padded_output_length = ({32'd0, output_length[bank]} + 64'd3) & ~64'd3;
    wire [63:0] output_end = OUTPUT_OFFSET + padded_output_length;
    wire memory_allowed = !isolated && ACTIVE_STREAMS[bank] && address_register[1:0] == 0 &&
                          (request_write ? (input_available[bank] && !lease_valid[bank] && bank_offset < INPUT_BYTES) :
                                           (lease_valid[bank] && bank_offset >= OUTPUT_OFFSET && bank_offset < output_end));
    wire selected_stream = request_address[0];
    wire descriptor_bank = request_address[4];
    wire [3:0] register_word = request_address[3:0];

    for (genvar lane = 0; lane < 2; lane++) begin : lanes
        assign command[lane] = descriptor_words[lane][COMMAND_BITS-1:0];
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
            lease_valid <= 0;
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
                    if (request_address[7:3] == 5'b00010) begin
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
                            8'h1a: if (request_write && !swap_valid && swap_ready && request_data[0]) begin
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
                            8'h60, 8'h61: if (request_write && command_ready[selected_stream] &&
                                              !command_valid[selected_stream] && ACTIVE_STREAMS[selected_stream])
                                              command_valid[selected_stream] <= 1;
                                          else response_error <= 1;
                            8'h62, 8'h63: if (request_write) complete_descriptor_pop(selected_stream);
                                          else response_error <= 1;
                            8'h64, 8'h65: if (request_write && lease_valid[selected_stream] && !isolated) begin
                                              output_release_valid[selected_stream] <= 1;
                                              lease_valid[selected_stream] <= 0;
                                          end else response_error <= 1;
                            8'h66, 8'h67: if (request_write && stream_reset_ready[selected_stream] &&
                                              !lease_valid[selected_stream] && !isolated && ACTIVE_STREAMS[selected_stream])
                                              stream_reset_valid[selected_stream] <= 1;
                                          else response_error <= 1;
                            8'h68: response_data <= {20'd0, stream_reset_done, input_available, lease_valid,
                                                     completion_valid, command_valid, command_ready & ACTIVE_STREAMS};
                            8'h69: response_data <= stream_epoch[0];
                            8'h6a: response_data <= stream_epoch[1];
                            8'h70: if (request_write) address_register[31:0] <= request_data;
                                   else response_data <= address_register[31:0];
                            8'h71: if (request_write) address_register[63:32] <= request_data;
                                   else response_data <= address_register[63:32];
                            8'h72: begin
                                // The range check admits the transaction. Its payload
                                // matters to the bridge once memory_request_valid rises.
                                memory_request_address <= address_register;
                                memory_request_data <= request_data;
                                if (memory_allowed) begin
                                    response_valid <= 0;
                                    memory_request_write <= request_write;
                                    memory_request_bank <= bank;
                                    state <= ISSUE_MEMORY;
                                end else response_error <= 1;
                            end
                            default: response_error <= 1;
                        endcase
                    end
                end
                ISSUE_MEMORY: if (memory_request_ready) state <= WAIT_MEMORY;
                WAIT_MEMORY: if (memory_response_valid) begin
                    response_valid <= 1;
                    response_error <= memory_response_error;
                    response_data <= memory_response_data;
                    if (!memory_response_error)
                        address_register <= address_register + 64'd4;
                    state <= IDLE;
                end
                default: state <= IDLE;
            endcase
        end
    end
endmodule
