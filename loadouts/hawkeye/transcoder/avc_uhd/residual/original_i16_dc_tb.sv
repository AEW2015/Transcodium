// Test-only arithmetic handoff to the production CABAC residual RTL.
module original_i16_dc_tb #(
    parameter bit CATEGORY1_AC = 1'b0
) (
    input  logic               clk, rst,
    input  logic               seed_valid,
    output logic               seed_ready,
    input  logic [8:0]         seed_range, seed_offset,
    input  logic signed [6:0]  slice_qpy,
    input  logic               bit_valid,
    output logic               bit_ready,
    input  logic               bit_data,
    output logic [8:0]         cod_range, cod_offset,

    input  logic               map_start,
    output logic               map_ready,
    output logic               map_valid,
    input  logic               map_accept,
    output logic               map_error, map_coded,
    output logic [15:0]        map_significant,
    output logic [3:0]         map_last,
    output logic [4:0]         map_nonzero,

    input  logic               level_start,
    output logic               level_ready,
    input  logic [4:0]         level_eq1, level_gt1,
    output logic               level_valid,
    input  logic               level_accept,
    output logic               level_error,
    output logic signed [15:0] level_value
);
    typedef enum logic [1:0] {PICK, FROM_ROM, COMMAND, RESPONSE} backend_t;
    backend_t backend;
    logic map_req, level_req, map_rsp_ready, level_rsp_ready;
    logic [8:0] map_context, level_context, picked_context, pending_context;
    logic [1:0] level_mode, picked_mode, engine_mode;
    logic pending_level;
    logic [511:0] updated;
    logic [6:0] context_bank[512];
    logic choose_level, rom_req, rom_valid, coeff_valid;
    logic signed [7:0] coeff_m, coeff_n;
    logic [5:0] initial_state, engine_state;
    logic initial_mps, engine_mps;
    logic command_ready, response_valid, response_ready;
    logic response_bin, response_context_valid, response_mps, response_error;
    logic [5:0] response_state;
    logic backend_error, delivered_error;

    assign choose_level = level_req;
    assign picked_context = choose_level ? level_context : map_context;
    assign picked_mode = choose_level ? level_mode : 2'd0;
    assign rom_req = !rst && backend == PICK && (map_req || level_req) &&
                     picked_mode == 0 && !updated[picked_context];
    assign response_ready = backend == RESPONSE && (pending_level ? level_rsp_ready : map_rsp_ready);
    assign delivered_error = backend_error || response_error || (engine_mode == 0 && !response_context_valid);

    avc_cabac_context_rom context_rom (
        .clk, .rst, .req_valid(rom_req), .req_model(2'd0), .req_context({1'b0, picked_context}),
        .rsp_valid(rom_valid), .coeff_valid, .coeff_m, .coeff_n
    );
    avc_cabac_context_init context_init (
        .coeff_m, .coeff_n, .slice_qpy, .context_state(initial_state), .context_mps(initial_mps)
    );
    avc_cabac_bin_decoder arithmetic (
        .clk, .rst, .test_seed_valid(seed_valid), .test_seed_range(seed_range), .test_seed_offset(seed_offset),
        .start_valid(1'b0), .start_ready(seed_ready), .start_done(), .start_error(),
        .bit_valid, .bit_ready, .bit_data,
        .cmd_valid(backend == COMMAND), .cmd_ready(command_ready),
        .cmd_mode(engine_mode), .cmd_state(engine_state), .cmd_mps(engine_mps),
        .rsp_valid(response_valid), .rsp_ready(response_ready), .rsp_bin(response_bin),
        .rsp_context_valid(response_context_valid), .rsp_state(response_state), .rsp_mps(response_mps),
        .rsp_error(response_error), .cod_range, .cod_offset
    );

    avc_cabac_i16_dc_map #(.TAG_BITS(1), .CATEGORY1_AC(CATEGORY1_AC)) significance (
        .clk, .rst, .in_valid(map_start), .in_ready(map_ready), .in_tag(1'b0),
        .in_coded_known(1'b0), .in_coded(1'b0),
        .left_available(1'b0), .left_pcm(1'b0), .left_i16(1'b0), .left_dc_coded(1'b0),
        .top_available(1'b0), .top_pcm(1'b0), .top_i16(1'b0), .top_dc_coded(1'b0),
        .bin_req_valid(map_req), .bin_req_ready(backend == PICK && !choose_level), .bin_req_context(map_context),
        .bin_rsp_valid(backend == RESPONSE && response_valid && !pending_level),
        .bin_rsp_ready(map_rsp_ready), .bin_rsp_value(response_bin), .bin_rsp_error(delivered_error),
        .out_valid(map_valid), .out_ready(map_accept), .out_tag(), .out_error(map_error),
        .out_coded(map_coded), .out_significant(map_significant), .out_last(map_last), .out_nonzero(map_nonzero)
    );
    avc_cabac_i16_dc_level #(.TAG_BITS(1), .CATEGORY1_AC(CATEGORY1_AC)) coefficient (
        .clk, .rst, .in_valid(level_start), .in_ready(level_ready), .in_tag(1'b0),
        .in_eq1(level_eq1), .in_gt1(level_gt1),
        .bin_req_valid(level_req), .bin_req_ready(backend == PICK),
        .bin_req_mode(level_mode), .bin_req_context(level_context),
        .bin_rsp_valid(backend == RESPONSE && response_valid && pending_level),
        .bin_rsp_ready(level_rsp_ready), .bin_rsp_value(response_bin), .bin_rsp_error(delivered_error),
        .out_valid(level_valid), .out_ready(level_accept), .out_tag(), .out_error(level_error), .out_level(level_value)
    );

    always_ff @(posedge clk) begin
        if (rst) begin
            backend <= PICK;
            updated <= 0;
        end else begin
            if (seed_valid && seed_ready) updated <= 0;
            case (backend)
                PICK: if (map_req || level_req) begin
                    pending_context <= picked_context;
                    pending_level <= choose_level;
                    engine_mode <= picked_mode;
                    backend_error <= 0;
                    if (picked_mode != 0) begin
                        engine_state <= 0;
                        engine_mps <= 0;
                        backend <= COMMAND;
                    end else if (updated[picked_context]) begin
                        {engine_state, engine_mps} <= context_bank[picked_context];
                        backend <= COMMAND;
                    end else begin
                        backend <= FROM_ROM;
                    end
                end
                FROM_ROM: if (rom_valid) begin
                    backend_error <= !coeff_valid;
                    engine_state <= initial_state;
                    engine_mps <= initial_mps;
                    backend <= COMMAND;
                end
                COMMAND: if (command_ready) backend <= RESPONSE;
                RESPONSE: if (response_ready && response_valid) begin
                    if (engine_mode == 0 && !delivered_error) begin
                        context_bank[pending_context] <= {response_state, response_mps};
                        updated[pending_context] <= 1;
                    end
                    backend <= PICK;
                end
                default: backend <= PICK;
            endcase
        end
    end
endmodule
