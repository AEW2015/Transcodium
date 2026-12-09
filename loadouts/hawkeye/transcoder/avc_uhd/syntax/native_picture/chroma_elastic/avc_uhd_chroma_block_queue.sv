// Two queued chroma blocks. Empty traffic falls through without an added cycle.
module avc_uhd_chroma_block_queue #(
    parameter int WIDTH = 280
) (
    input logic clk, flush,
    input logic in_valid,
    output logic in_ready,
    input logic [WIDTH-1:0] in_data,
    output logic out_valid,
    input logic out_ready,
    output logic [WIDTH-1:0] out_data,
    output logic [1:0] occupancy
);
    logic [WIDTH-1:0] entries [2];
    logic write_index, read_index;
    logic store, pop;

    assign out_valid = !flush && (occupancy != 0 || in_valid);
    assign out_data = occupancy != 0 ? entries[read_index] : in_data;
    assign in_ready = !flush && (occupancy != 2 || out_ready);
    assign store = in_valid && in_ready && (occupancy != 0 || !out_ready);
    assign pop = out_valid && out_ready && occupancy != 0;

    always_ff @(posedge clk) begin
        if (flush) begin
            occupancy <= 0;
            write_index <= 0;
            read_index <= 0;
        end else begin
            if (store) begin
                entries[write_index] <= in_data;
                write_index <= !write_index;
            end
            if (pop) read_index <= !read_index;
            case ({store, pop})
                2'b10: occupancy <= occupancy + 2'd1;
                2'b01: occupancy <= occupancy - 2'd1;
                default: ;
            endcase
        end
    end
endmodule
