// Mirror the writeback state of the two progressive I16 map context ranges.
// Index selection and read ports stay local to SIG and LAST.
module avc_sony_i16_map_hot_context (
    input logic clk, reset,
    input logic write_valid,
    input logic [8:0] write_index,
    input logic [6:0] write_context,
    input logic [8:0] read_index,
    output logic read_hit,
    output logic [6:0] read_context
);
    localparam logic [8:0] SIG_FIRST = 105, SIG_LAST = 133, LAST_FIRST = 166, LAST_LAST = 194;
    logic [28:0] sig_valid, last_valid;
    logic [6:0] significant_contexts [29], last_contexts [29];
    logic [4:0] sig_read, last_read, sig_write, last_write;
    logic sig_hit, last_hit;

    assign sig_read = read_index[4:0] - SIG_FIRST[4:0];
    assign last_read = read_index[4:0] - LAST_FIRST[4:0];
    assign sig_write = write_index[4:0] - SIG_FIRST[4:0];
    assign last_write = write_index[4:0] - LAST_FIRST[4:0];
    assign sig_hit = read_index >= SIG_FIRST && read_index <= SIG_LAST && sig_valid[sig_read];
    assign last_hit = read_index >= LAST_FIRST && read_index <= LAST_LAST && last_valid[last_read];
    assign read_hit = !reset && (sig_hit || last_hit);
    assign read_context = sig_hit ? significant_contexts[sig_read] : last_hit ? last_contexts[last_read] : '0;

    always_ff @(posedge clk) begin
        if (reset) begin
            sig_valid <= '0;
            last_valid <= '0;
        end else if (write_valid) begin
            if (write_index >= SIG_FIRST && write_index <= SIG_LAST) begin
                sig_valid[sig_write] <= 1;
                significant_contexts[sig_write] <= write_context;
            end
            if (write_index >= LAST_FIRST && write_index <= LAST_LAST) begin
                last_valid[last_write] <= 1;
                last_contexts[last_write] <= write_context;
            end
        end
    end
endmodule
