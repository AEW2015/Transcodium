// Keep the return order of ordinary reads and write verification reads on
// one native EMIF command port. Each read command expects one response beat.
module hawkeye_emif_command_mux #(
    parameter int ADDRESS_WIDTH = 25,
    parameter int DEPTH = 64
) (
    input logic clk,
    input logic reset_n,
    input logic read_valid,
    output logic read_ready,
    input logic [ADDRESS_WIDTH-1:0] read_address,
    output logic read_returned,
    input logic priority_valid,
    output logic priority_ready,
    input logic priority_write,
    input logic [ADDRESS_WIDTH-1:0] priority_address,
    output logic priority_returned,
    output logic amm_read,
    output logic amm_write,
    output logic [ADDRESS_WIDTH-1:0] amm_address,
    input logic amm_ready,
    input logic amm_readdatavalid
);
    localparam int INDEX_BITS = $clog2(DEPTH);
    logic [DEPTH-1:0] priority_tags;
    logic [INDEX_BITS-1:0] head, tail;
    logic [INDEX_BITS:0] queued;
    logic stalled, stalled_priority;
    logic use_priority, valid, write_command, room, read_issued, returned;

    assign use_priority = stalled ? stalled_priority : priority_valid;
    assign valid = use_priority ? priority_valid : read_valid;
    assign write_command = use_priority && priority_write;
    assign room = queued != (INDEX_BITS + 1)'(DEPTH);
    assign amm_read = valid && !write_command && room;
    assign amm_write = valid && write_command;
    assign amm_address = use_priority ? priority_address : read_address;
    assign read_ready = !use_priority && room && amm_ready;
    assign priority_ready = use_priority && (write_command || room) && amm_ready;
    assign read_issued = amm_read && amm_ready;
    assign returned = amm_readdatavalid && queued != 0;
    assign read_returned = returned && !priority_tags[head];
    assign priority_returned = returned && priority_tags[head];

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            head <= 0;
            tail <= 0;
            queued <= 0;
            stalled <= 0;
            stalled_priority <= 0;
        end else begin
            stalled <= (amm_read || amm_write) && !amm_ready;
            if (amm_read || amm_write)
                stalled_priority <= use_priority;
            if (read_issued) begin
                priority_tags[tail] <= use_priority;
                tail <= tail + 1'b1;
            end
            if (returned)
                head <= head + 1'b1;
            case ({read_issued, returned})
                2'b10: queued <= queued + 1'b1;
                2'b01: queued <= queued - 1'b1;
                default: begin end
            endcase
        end
    end
endmodule
