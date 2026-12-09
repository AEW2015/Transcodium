// Local mirrors of the sixteen coded-block contexts used by this slice.
module avc_sony_cbf_hot_context (
    input logic clk, reset,
    input logic write_valid,
    input logic [8:0] write_index,
    input logic [6:0] write_context,
    input logic [8:0] read_index,
    output logic read_hit,
    output logic [6:0] read_context
);
    localparam logic [8:0] LUMA_FIRST = 9'd85, LUMA_LAST = 9'd92;
    localparam logic [8:0] CHROMA_FIRST = 9'd97, CHROMA_LAST = 9'd104;
    logic [7:0] luma_valid, chroma_valid;
    logic [6:0] luma_contexts [8], chroma_contexts [8];
    logic [2:0] luma_read, chroma_read, luma_write, chroma_write;
    logic luma_hit, chroma_hit;

    assign luma_read = read_index[2:0] - LUMA_FIRST[2:0];
    assign chroma_read = read_index[2:0] - CHROMA_FIRST[2:0];
    assign luma_write = write_index[2:0] - LUMA_FIRST[2:0];
    assign chroma_write = write_index[2:0] - CHROMA_FIRST[2:0];
    assign luma_hit = !reset && read_index >= LUMA_FIRST && read_index <= LUMA_LAST && luma_valid[luma_read];
    assign chroma_hit = !reset && read_index >= CHROMA_FIRST && read_index <= CHROMA_LAST && chroma_valid[chroma_read];
    assign read_hit = luma_hit || chroma_hit;
    assign read_context = luma_hit ? luma_contexts[luma_read] : chroma_hit ? chroma_contexts[chroma_read] : '0;

    always_ff @(posedge clk) begin
        if (reset) begin
            luma_valid <= 0;
            chroma_valid <= 0;
        end else if (write_valid) begin
            if (write_index >= LUMA_FIRST && write_index <= LUMA_LAST) begin
                luma_valid[luma_write] <= 1;
                luma_contexts[luma_write] <= write_context;
            end
            if (write_index >= CHROMA_FIRST && write_index <= CHROMA_LAST) begin
                chroma_valid[chroma_write] <= 1;
                chroma_contexts[chroma_write] <= write_context;
            end
        end
    end
endmodule
