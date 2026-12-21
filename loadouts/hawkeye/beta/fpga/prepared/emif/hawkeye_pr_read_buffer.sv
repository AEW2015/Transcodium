// Single-clock elastic stage for all AXI R fields crossing the PR partition.
// Neither direction of the interface has a combinational ready/valid path.
module hawkeye_pr_read_buffer #(
    parameter int WIDTH = 266,
    parameter bit PARITY_STORAGE = 1'b0,
    parameter bit CAPTURE_IDLE_DATA = 1'b0,
    parameter bit REGISTER_OUTPUT = 1'b0,
    parameter bit INDEPENDENT_OCCUPANCY_FLAGS = 1'b0,
    parameter bit USE_HELD_VALID = 1'b0
) (
    input logic clk,
    input logic reset_n,
    input logic input_valid,
    output logic input_ready,
    input logic [WIDTH-1:0] input_payload,
    output logic output_valid,
    input logic output_ready,
    output logic [WIDTH-1:0] output_payload,
    output logic empty
);
    logic [1:0] occupied;
    logic read_bank, write_bank;
    logic [WIDTH-1:0] head, spare;
    wire push = input_valid && input_ready;
    wire buffer_empty = INDEPENDENT_OCCUPANCY_FLAGS ? !occupied[0] : occupied == 0;
    wire buffer_full = INDEPENDENT_OCCUPANCY_FLAGS ? occupied[1] : occupied == 2;
    wire buffer_valid = reset_n && !buffer_empty;
    wire [WIDTH-1:0] buffer_payload = PARITY_STORAGE && read_bank ? spare : head;
    logic buffer_ready;
    wire pop = buffer_valid && buffer_ready;

    assign input_ready = reset_n && occupied < 2;

    if (REGISTER_OUTPUT) begin : registered_output
        logic held_valid;
        (* preserve, dont_retime *) logic [WIDTH-1:0] held_payload;
        assign buffer_ready = !held_valid || output_ready;
        assign empty = buffer_empty && !held_valid;
        // held_valid itself has an asynchronous clear. The Bank A arbiter
        // can use this flop directly instead of routing reset into its grant.
        assign output_valid = USE_HELD_VALID ? held_valid : (reset_n && held_valid);
        assign output_payload = held_payload;
        always_ff @(posedge clk or negedge reset_n) begin
            if (!reset_n) held_valid <= 0;
            else if (buffer_ready) held_valid <= buffer_valid;
        end
        always_ff @(posedge clk)
            if (buffer_ready) held_payload <= buffer_payload;
    end else begin : direct_output
        assign buffer_ready = output_ready;
        assign empty = buffer_empty;
        assign output_valid = buffer_valid;
        assign output_payload = buffer_payload;
    end

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            occupied <= 0;
            read_bank <= 0;
            write_bank <= 0;
        end else begin
            if (PARITY_STORAGE) begin
                if (pop) read_bank <= ~read_bank;
                if (push) write_bank <= ~write_bank;
            end
            if (INDEPENDENT_OCCUPANCY_FLAGS) begin
                // Bit zero tracks any queued item. Bit one tracks both.
                // A pop only empties a sole item and always clears full.
                // The existing ready rule prevents a push while full.
                occupied[0] <= push || occupied[1] || (occupied[0] && !pop);
                occupied[1] <= !pop && (occupied[1] || (occupied[0] && push));
            end else begin
                case ({push, pop})
                    2'b10: occupied <= occupied + 1'b1;
                    2'b01: occupied <= occupied - 1'b1;
                    default: begin end
                endcase
            end
        end
    end

    always_ff @(posedge clk) begin
        if (PARITY_STORAGE) begin
            // Consumer response decode can advance the read parity but never
            // gates a data-bank write. These registers don't copy on a pop.
            // A free parity bank can sample privately before a valid command.
            // Only push publishes the bank through the occupancy and parity state.
            if ((CAPTURE_IDLE_DATA ? occupied < 2 : push) && !write_bank) head <= input_payload;
            if ((CAPTURE_IDLE_DATA ? occupied < 2 : push) && write_bank) spare <= input_payload;
        end else if (CAPTURE_IDLE_DATA) begin
            // Empty banks can sample data independently of the producer's
            // ownership and valid bits. Occupancy still uses the real push.
            if (input_ready && (buffer_empty || pop))
                head <= input_payload;
            else if (pop && buffer_full)
                head <= spare;
            if (input_ready && !buffer_empty && !pop)
                spare <= input_payload;
        end else begin
            if (push && (buffer_empty || pop))
                head <= input_payload;
            else if (pop && buffer_full)
                head <= spare;
            if (push && !buffer_empty && !pop)
                spare <= input_payload;
        end
    end
endmodule
