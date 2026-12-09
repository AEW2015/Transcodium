// Mirror the committed I16 luma DC and AC level context states.
module avc_sony_i16_level_hot_context (
    input logic clk, reset,
    input logic write_valid,
    input logic [8:0] write_index,
    input logic [6:0] write_context,
    input logic [8:0] read_index,
    output logic read_hit,
    output logic [6:0] read_context
);
    localparam logic [8:0] DC_FIRST = 227, DC_LAST = 236, AC_FIRST = 237, AC_LAST = 246;
    logic [9:0] dc_valid, ac_valid;
    logic [6:0] dc_contexts [10], ac_contexts [10];
    logic [3:0] dc_read, ac_read, dc_write, ac_write;
    logic dc_hit, ac_hit;

    assign dc_read = read_index[3:0] - DC_FIRST[3:0];
    assign ac_read = read_index[3:0] - AC_FIRST[3:0];
    assign dc_write = write_index[3:0] - DC_FIRST[3:0];
    assign ac_write = write_index[3:0] - AC_FIRST[3:0];
    assign dc_hit = !reset && read_index >= DC_FIRST && read_index <= DC_LAST && dc_valid[dc_read];
    assign ac_hit = !reset && read_index >= AC_FIRST && read_index <= AC_LAST && ac_valid[ac_read];
    assign read_hit = dc_hit || ac_hit;
    assign read_context = dc_hit ? dc_contexts[dc_read] : ac_hit ? ac_contexts[ac_read] : '0;

    always_ff @(posedge clk) begin
        if (reset) begin
            dc_valid <= '0;
            ac_valid <= '0;
        end else if (write_valid) begin
            if (write_index >= DC_FIRST && write_index <= DC_LAST) begin
                dc_valid[dc_write] <= 1;
                dc_contexts[dc_write] <= write_context;
            end
            if (write_index >= AC_FIRST && write_index <= AC_LAST) begin
                ac_valid[ac_write] <= 1;
                ac_contexts[ac_write] <= write_context;
            end
        end
    end
endmodule
