// Test-only CABAC state injection and fresh progressive I-slice context bank.
module original_cabac_seed_backend (
    input  logic clk, rst,
    input  logic seed_valid,
    output logic seed_ready,
    input  logic [8:0] seed_range, seed_offset,
    input  logic signed [6:0] slice_qpy,
    input  logic bit_valid, bit_data,
    output logic bit_ready,
    output logic [8:0] cod_range, cod_offset,
    input  logic request_valid,
    output logic request_ready,
    input  logic [8:0] request_context,
    input  logic [1:0] request_mode,
    output logic response_valid,
    input  logic response_ready,
    output logic response_bin, error
);
    typedef enum logic [1:0] {IDLE, FROM_ROM, COMMAND, RESPONSE} backend_t;
    backend_t backend;
    logic [8:0] pending_context;
    logic [1:0] pending_mode;
    logic [511:0] updated;
    logic [6:0] contexts[512];
    logic rom_valid, coeff_valid;
    logic signed [7:0] coeff_m, coeff_n;
    logic [5:0] initial_state, state_value, response_state;
    logic initial_mps, mps, response_mps, cmd_ready;
    logic arithmetic_valid, response_context_valid, response_error, invalid_context;

    assign request_ready = backend == IDLE;
    assign response_valid = backend == RESPONSE && arithmetic_valid;
    assign error = invalid_context || response_error || (pending_mode == 0 && !response_context_valid);

    avc_cabac_context_rom context_rom (
        .clk, .rst, .req_valid(request_ready && request_valid && request_mode == 0 && !updated[request_context]),
        .req_model(2'd0), .req_context({1'b0, request_context}),
        .rsp_valid(rom_valid), .coeff_valid, .coeff_m, .coeff_n
    );
    avc_cabac_context_init context_init (
        .coeff_m, .coeff_n, .slice_qpy, .context_state(initial_state), .context_mps(initial_mps)
    );
    avc_cabac_bin_decoder arithmetic (
        .clk, .rst, .test_seed_valid(seed_valid), .test_seed_range(seed_range), .test_seed_offset(seed_offset),
        .start_valid(1'b0), .start_ready(seed_ready), .start_done(), .start_error(), .bit_valid, .bit_ready, .bit_data,
        .cmd_valid(backend == COMMAND), .cmd_ready, .cmd_mode(pending_mode), .cmd_state(state_value), .cmd_mps(mps),
        .rsp_valid(arithmetic_valid), .rsp_ready(backend == RESPONSE && response_ready), .rsp_bin(response_bin),
        .rsp_context_valid(response_context_valid), .rsp_state(response_state), .rsp_mps(response_mps),
        .rsp_error(response_error), .cod_range, .cod_offset
    );

    always_ff @(posedge clk) begin
        if (rst) begin
            backend <= IDLE;
            updated <= 0;
        end else begin
            if (seed_valid && seed_ready) updated <= 0;
            case (backend)
                IDLE: if (request_valid) begin
                    pending_context <= request_context;
                    pending_mode <= request_mode;
                    invalid_context <= 0;
                    if (request_mode != 0) begin
                        {state_value, mps} <= 0;
                        backend <= COMMAND;
                    end else if (updated[request_context]) begin
                        {state_value, mps} <= contexts[request_context];
                        backend <= COMMAND;
                    end else begin
                        backend <= FROM_ROM;
                    end
                end
                FROM_ROM: if (rom_valid) begin
                    invalid_context <= !coeff_valid;
                    {state_value, mps} <= {initial_state, initial_mps};
                    backend <= COMMAND;
                end
                COMMAND: if (cmd_ready) backend <= RESPONSE;
                RESPONSE: if (response_ready && arithmetic_valid) begin
                    if (pending_mode == 0 && !error) begin
                        contexts[pending_context] <= {response_state, response_mps};
                        updated[pending_context] <= 1;
                    end
                    backend <= IDLE;
                end
                default: backend <= IDLE;
            endcase
        end
    end
endmodule
