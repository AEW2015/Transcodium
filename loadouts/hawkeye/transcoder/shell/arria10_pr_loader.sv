// Static adapter for the alt_pr Avalon-MM slave. All interfaces share clk.
// The image provider streams a verified partial in little-endian DWORDs.
module arria10_pr_loader #(
    parameter int WATCHDOG_CYCLES = 100000000
) (
    input  logic        clk,
    input  logic        reset_n,
    input  logic        isolated,

    input  logic        load_valid,
    output logic        load_ready,
    input  logic [31:0] load_persona_id,
    output logic        load_result_valid,
    input  logic        load_result_ready,
    output logic        load_succeeded,

    output logic        image_start_valid,
    input  logic        image_start_ready,
    output logic [31:0] image_persona_id,
    input  logic        image_idle,
    output logic        image_abort,
    input  logic        image_error,
    input  logic        image_word_valid,
    output logic        image_word_ready,
    input  logic [31:0] image_word_data,
    input  logic        image_word_last,

    output logic        pr_nreset,
    output logic [3:0]  pr_address,
    output logic        pr_read,
    output logic        pr_write,
    output logic [31:0] pr_writedata,
    input  logic [31:0] pr_readdata,
    input  logic        pr_waitrequest,
    output logic [2:0]  last_pr_status,
    output logic [2:0]  failure_reason
);
    localparam logic [3:0] DATA_REGISTER = 4'd0;
    localparam logic [3:0] STATUS_REGISTER = 4'd1;
    localparam logic [2:0] PR_RESET = 3'd0;
    localparam logic [2:0] PR_ACTIVE = 3'd4;
    localparam logic [2:0] PR_SUCCESS = 3'd5;

    localparam logic [2:0] FAILURE_NONE = 3'd0;
    localparam logic [2:0] FAILURE_IMAGE = 3'd1;
    localparam logic [2:0] FAILURE_STATUS = 3'd2;
    localparam logic [2:0] FAILURE_TIMEOUT = 3'd3;
    localparam logic [2:0] FAILURE_ISOLATION = 3'd4;

    typedef enum logic [3:0] {
        IDLE, OPEN_IMAGE, RESET_IP, CHECK_RESET, START_IP, WAIT_ACTIVE,
        WRITE_IMAGE, WAIT_COMPLETE, RESET_FAILED_IP, RESULT
    } state_t;

    localparam int WATCHDOG_WIDTH = WATCHDOG_CYCLES > 1 ? $clog2(WATCHDOG_CYCLES) : 1;
    state_t state;
    logic [WATCHDOG_WIDTH-1:0] idle_cycles;
    logic [1:0] reset_cycles;
    logic progress, waiting;
    wire [2:0] status = pr_readdata[4:2];
    wire read_status = pr_read && !pr_waitrequest;
    wire word_accepted = image_word_valid && image_word_ready;
    wire timeout = idle_cycles == WATCHDOG_WIDTH'(WATCHDOG_CYCLES - 1) && !progress;
    wire active_load = waiting || state == RESET_IP;

    assign load_ready = state == IDLE && isolated && image_idle && !image_abort;
    assign load_result_valid = state == RESULT;
    assign load_succeeded = failure_reason == FAILURE_NONE;
    assign image_start_valid = isolated && state == OPEN_IMAGE;
    assign image_word_ready = isolated && state == WRITE_IMAGE && !pr_waitrequest && !image_error;
    assign pr_nreset = reset_n && state != RESET_IP && state != RESET_FAILED_IP &&
                       (!active_load || (isolated && !image_error));
    assign pr_address = state == WRITE_IMAGE ? DATA_REGISTER : STATUS_REGISTER;
    assign pr_read = isolated && (state == CHECK_RESET || state == WAIT_ACTIVE || state == WAIT_COMPLETE);
    assign pr_write = isolated && (state == START_IP || (state == WRITE_IMAGE && image_word_valid && !image_error));
    assign pr_writedata = state == START_IP ? 32'd1 : image_word_data;

    always_comb begin
        waiting = 1'b1;
        case (state)
            OPEN_IMAGE:    progress = image_start_ready;
            CHECK_RESET:   progress = read_status && status == PR_RESET;
            START_IP:      progress = !pr_waitrequest;
            WAIT_ACTIVE:   progress = read_status && status != PR_RESET;
            WRITE_IMAGE:   progress = word_accepted;
            WAIT_COMPLETE: progress = read_status && status != PR_ACTIVE;
            default: begin
                waiting = 1'b0;
                progress = 1'b0;
            end
        endcase
    end

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            state <= IDLE;
            idle_cycles <= '0;
            reset_cycles <= '0;
            image_persona_id <= '0;
            image_abort <= 1'b0;
            last_pr_status <= '0;
            failure_reason <= FAILURE_NONE;
        end else begin
            if (waiting && !progress)
                idle_cycles <= idle_cycles + 1'b1;
            else
                idle_cycles <= '0;
            if (state == RESET_IP || state == RESET_FAILED_IP)
                reset_cycles <= reset_cycles + 1'b1;
            else
                reset_cycles <= '0;
            if (image_abort && image_idle)
                image_abort <= 1'b0;
            if (read_status)
                last_pr_status <= status;

            if (active_load && (!isolated || (waiting && timeout) || image_error)) begin
                if (!isolated)
                    failure_reason <= FAILURE_ISOLATION;
                else
                    failure_reason <= image_error ? FAILURE_IMAGE : FAILURE_TIMEOUT;
                image_abort <= 1'b1;
                state <= RESET_FAILED_IP;
            end else begin
                case (state)
                    IDLE: if (load_valid && load_ready) begin
                        image_persona_id <= load_persona_id;
                        failure_reason <= FAILURE_NONE;
                        last_pr_status <= '0;
                        state <= OPEN_IMAGE;
                    end
                    OPEN_IMAGE: if (image_start_ready) state <= RESET_IP;
                    RESET_IP: if (&reset_cycles) state <= CHECK_RESET;
                    CHECK_RESET: if (progress) state <= START_IP;
                    START_IP: if (progress) state <= WAIT_ACTIVE;
                    WAIT_ACTIVE: if (progress) begin
                        if (status == PR_ACTIVE) begin
                            state <= WRITE_IMAGE;
                        end else begin
                            failure_reason <= FAILURE_STATUS;
                            image_abort <= 1'b1;
                            state <= RESET_FAILED_IP;
                        end
                    end
                    WRITE_IMAGE: if (word_accepted && image_word_last) state <= WAIT_COMPLETE;
                    WAIT_COMPLETE: if (progress) begin
                        if (status == PR_SUCCESS) begin
                            state <= RESULT;
                        end else begin
                            failure_reason <= FAILURE_STATUS;
                            image_abort <= 1'b1;
                            state <= RESET_FAILED_IP;
                        end
                    end
                    RESET_FAILED_IP: if (&reset_cycles) state <= RESULT;
                    RESULT: if (load_result_ready) state <= IDLE;
                    default: state <= RESET_FAILED_IP;
                endcase
            end
        end
    end
endmodule
