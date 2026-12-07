module persona_switch #(
    parameter logic [255:0] BASE_ID = '0,
    parameter logic [31:0] INTERFACE_VERSION = 32'd1,
    parameter logic [31:0] BOOT_PERSONA_ID = 32'd1
) (
    input  logic         clk,
    input  logic         reset_n,

    input  logic         swap_valid,
    output logic         swap_ready,
    input  logic [255:0] swap_base_id,
    input  logic [31:0]  swap_interface_version,
    input  logic [31:0]  swap_persona_id,
    input  logic         swap_image_verified,

    input  logic [1:0]   stream_idle,
    input  logic         memory_idle,
    input  logic         dma_idle,
    input  logic         fences_idle,
    output logic         admission_open,
    input  logic [1:0]   random_access_completed,
    output logic [1:0]   random_access_required,

    output logic         isolated,
    output logic         persona_reset,
    output logic         load_valid,
    input  logic         load_ready,
    output logic [31:0]  load_persona_id,
    input  logic         load_result_valid,
    output logic         load_result_ready,
    input  logic         load_succeeded,
    input  logic         identity_valid,
    input  logic [31:0]  identity_persona_id,

    input  logic [31:0]  completion_generation,
    output logic         completion_generation_current,
    output logic [31:0]  generation,
    output logic [31:0]  running_persona_id,
    output logic [3:0]   control_state,
    output logic [2:0]   control_status
);
    typedef enum logic [3:0] {
        RESET_PERSONA = 4'd0,
        VERIFY_PERSONA = 4'd1,
        RUNNING = 4'd2,
        DRAIN = 4'd3,
        START_LOAD = 4'd4,
        WAIT_LOAD = 4'd5,
        FAILED = 4'd6
    } state_t;

    localparam logic [2:0] BUSY = 3'd0;
    localparam logic [2:0] ACTIVE = 3'd1;
    localparam logic [2:0] BAD_IMAGE = 3'd2;
    localparam logic [2:0] LOAD_FAILED = 3'd3;
    localparam logic [2:0] BAD_IDENTITY = 3'd4;

    state_t state;
    logic image_compatible;
    logic requested_image_compatible;

    assign control_state = state;
    assign swap_ready = state == RUNNING || state == FAILED;
    assign admission_open = state == RUNNING && !swap_valid;
    assign isolated = state != RUNNING && state != DRAIN;
    assign persona_reset = isolated && state != VERIFY_PERSONA;
    assign load_valid = state == START_LOAD;
    assign load_result_ready = state == WAIT_LOAD;
    assign completion_generation_current = !isolated && completion_generation == generation;
    assign image_compatible = swap_image_verified && swap_base_id == BASE_ID &&
                              swap_interface_version == INTERFACE_VERSION;

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            state <= RESET_PERSONA;
            control_status <= BUSY;
            generation <= 32'd0;
            running_persona_id <= 32'd0;
            load_persona_id <= BOOT_PERSONA_ID;
            requested_image_compatible <= 1'b0;
            random_access_required <= 2'b11;
        end else begin
            case (state)
                RESET_PERSONA: state <= VERIFY_PERSONA;
                VERIFY_PERSONA: if (identity_valid) begin
                    if (identity_persona_id == load_persona_id) begin
                        generation <= generation + 32'd1;
                        running_persona_id <= identity_persona_id;
                        random_access_required <= 2'b11;
                        control_status <= ACTIVE;
                        state <= RUNNING;
                    end else begin
                        control_status <= BAD_IDENTITY;
                        state <= FAILED;
                    end
                end
                RUNNING: begin
                    random_access_required <= random_access_required & ~random_access_completed;
                    if (swap_valid) begin
                        load_persona_id <= swap_persona_id;
                        requested_image_compatible <= image_compatible;
                        control_status <= BUSY;
                        state <= DRAIN;
                    end
                end
                DRAIN: begin
                    random_access_required <= random_access_required & ~random_access_completed;
                    if (&stream_idle && memory_idle && dma_idle && fences_idle) begin
                        if (requested_image_compatible) begin
                            state <= START_LOAD;
                        end else begin
                            control_status <= BAD_IMAGE;
                            state <= RUNNING;
                        end
                    end
                end
                START_LOAD: if (load_ready) state <= WAIT_LOAD;
                WAIT_LOAD: if (load_result_valid) begin
                    if (load_succeeded) begin
                        state <= RESET_PERSONA;
                    end else begin
                        control_status <= LOAD_FAILED;
                        state <= FAILED;
                    end
                end
                FAILED: if (swap_valid) begin
                    if (image_compatible) begin
                        load_persona_id <= swap_persona_id;
                        control_status <= BUSY;
                        state <= START_LOAD;
                    end else begin
                        control_status <= BAD_IMAGE;
                    end
                end
                default: begin
                    control_status <= LOAD_FAILED;
                    state <= FAILED;
                end
            endcase
        end
    end
endmodule
