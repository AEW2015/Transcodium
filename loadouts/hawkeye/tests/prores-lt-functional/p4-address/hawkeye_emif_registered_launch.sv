// Keep native read/write strobes local to the hard memory controller.
module hawkeye_emif_registered_launch #(
    parameter int WIDTH = 320
) (
    input  logic clk,
    input  logic reset_n,
    input  logic calibrated,
    input  logic command_valid,
    input  logic command_write,
    input  logic [WIDTH-1:0] command_payload,
    output logic command_ready,
    input  logic hmc_ready,
    output logic hmc_read,
    output logic hmc_write,
    output logic [WIDTH-1:0] hmc_payload,
    output logic empty
);
    logic read_pending, write_pending;

    assign empty = !read_pending && !write_pending;
    // Calibration loss suspends both ownership changes and HMC commands.
    // A waiting command resumes with the same payload after calibration.
    assign command_ready = reset_n && calibrated && (empty || hmc_ready);
    assign hmc_read = calibrated && read_pending;
    assign hmc_write = calibrated && write_pending;

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            read_pending <= 1'b0;
            write_pending <= 1'b0;
        end else if (command_ready) begin
            read_pending <= command_valid && !command_write;
            write_pending <= command_valid && command_write;
        end
    end

    // Sampling while free keeps publication out of the payload write enable.
    // A retiring command can be replaced on the same edge.
    always_ff @(posedge clk) begin
        if (command_ready)
            hmc_payload <= command_payload;
    end
endmodule
