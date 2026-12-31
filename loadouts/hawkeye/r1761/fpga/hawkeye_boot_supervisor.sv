// Boot independently of PCIe resets. Status is read over the shared host mailbox.
module hawkeye_boot_supervisor #(
    parameter int CLOCKS_PER_MS = 125000,
    parameter int CLOCK_TIMEOUT_MS = 3000,
    parameter int DDR_CAL_TIMEOUT_MS = 5000,
    parameter int DDR_TEST_TIMEOUT_MS = 1000
) (
    input  logic clk, reset_n,
    input  logic profile_done, profile_fault,
    input  logic references_ready,
    input  logic [1:0] calibrated_async, calibration_fault_async,
    input  logic [1:0] tested_async, test_fault_async,
    output logic memory_run, ready,
    output wire test_own,
    output wire [31:0] status
);
    typedef enum logic [2:0] { CLOCKS, CALIBRATE, VERIFY, READY, FAULT } phase_t;
    phase_t phase;
    logic [3:0] failure;
    logic [15:0] elapsed_ms;
    logic [$clog2(CLOCKS_PER_MS+1)-1:0] tick;
    logic [15:0] phase_ms;
    logic test_released;
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [7:0] memory_meta, memory_sync;
    wire [1:0] calibrated = memory_sync[7:6];
    wire [1:0] calibration_fault = memory_sync[5:4];
    wire [1:0] tested = memory_sync[3:2];
    wire [1:0] test_fault = memory_sync[1:0];
    wire millisecond = tick == $bits(tick)'(CLOCKS_PER_MS - 1);

    // Retain the test mux on a boot failure. In particular, never hand a
    // timed-out test transaction to the codec's response path.
    assign test_own = !test_released;
    assign status = {elapsed_ms, failure, memory_run, test_own, 2'b00, tested, calibrated,
                     profile_done && references_ready, phase};

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            memory_meta <= '0;
            memory_sync <= '0;
        end else begin
            memory_meta <= {calibrated_async, calibration_fault_async, tested_async, test_fault_async};
            memory_sync <= memory_meta;
        end
    end

    task automatic fail(input logic [3:0] reason);
        phase <= FAULT;
        failure <= reason;
        ready <= 1'b0;
    endtask

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            phase <= CLOCKS;
            failure <= '0;
            elapsed_ms <= '0;
            phase_ms <= '0;
            tick <= '0;
            memory_run <= 1'b0;
            ready <= 1'b0;
            test_released <= 1'b0;
        end else begin
            tick <= millisecond ? '0 : tick + 1'b1;
            if (millisecond && phase != READY && phase != FAULT) begin
                elapsed_ms <= elapsed_ms + 1'b1;
                phase_ms <= phase_ms + 1'b1;
            end
            case (phase)
                CLOCKS: begin
                    if (profile_fault) fail(4'd1);
                    else if (profile_done && references_ready) begin
                        memory_run <= 1'b1;
                        phase_ms <= '0;
                        phase <= CALIBRATE;
                    end else if (phase_ms >= 16'(CLOCK_TIMEOUT_MS)) fail(4'd2);
                end
                CALIBRATE: begin
                    if (calibration_fault[0]) fail(4'd3);
                    else if (calibration_fault[1]) fail(4'd4);
                    else if (!references_ready) fail(4'd2);
                    else if (&calibrated) begin
                        phase_ms <= '0;
                        phase <= VERIFY;
                    end else if (phase_ms >= 16'(DDR_CAL_TIMEOUT_MS)) fail(4'd5);
                end
                VERIFY: begin
                    if (test_fault[0]) fail(4'd6);
                    else if (test_fault[1]) fail(4'd7);
                    else if (!references_ready || !(&calibrated) || (|calibration_fault)) fail(4'd5);
                    else if (&tested) begin
                        test_released <= 1'b1;
                        ready <= 1'b1;
                        phase <= READY;
                    end
                    else if (phase_ms >= 16'(DDR_TEST_TIMEOUT_MS)) fail(4'd8);
                end
                READY: if (!references_ready || !(&calibrated) || (|calibration_fault)) fail(4'd9);
                FAULT: begin end
                default: fail(4'd15);
            endcase
        end
    end
endmodule
