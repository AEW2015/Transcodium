// Read a fenced tight 1080p NV12 surface in 16x16 coding-unit order and
// return the accepted sample count with the reader's terminal status.
module p4v2_pcm_coding_unit_reader #(
    parameter int READ_WINDOW = 0
) (
    input  logic clk, reset,
    input  logic cmd_valid,
    output logic cmd_ready,
    input  logic [32:0] luma_base, chroma_base,
    output logic arvalid,
    input  logic arready,
    output logic [32:0] araddr,
    input  logic rvalid,
    output logic rready,
    input  logic rlast,
    input  logic [1:0] rresp,
    input  logic [255:0] rdata,
    output logic sample_valid,
    input  logic sample_ready,
    output logic [7:0] sample_data,
    output logic sample_last,
    output logic done_valid,
    input  logic done_ready,
    output logic [21:0] done_bytes,
    output logic [7:0] done_status
);
    logic [63:0] reader_araddr;
    logic [1:0] reader_status;

    assign araddr = reader_araddr[32:0];
    assign done_status = {6'd0, reader_status};

    if (READ_WINDOW == 0) begin : ordered
        p4v2_nv12_coding_unit_reader reader (
            .clk, .reset, .cmd_valid, .cmd_ready,
            .luma_base({31'd0, luma_base}), .chroma_base({31'd0, chroma_base}),
            .arvalid, .arready, .araddr(reader_araddr),
            .rvalid, .rready, .rlast, .rresp, .rdata,
            .sample_valid, .sample_ready, .sample_data, .sample_last,
            .done_valid, .done_ready, .done_status(reader_status)
        );
    end else begin : windowed
        p4v2_nv12_coding_unit_reader_window #(.READ_WINDOW(READ_WINDOW)) reader (
            .clk, .reset, .cmd_valid, .cmd_ready,
            .luma_base({31'd0, luma_base}), .chroma_base({31'd0, chroma_base}),
            .arvalid, .arready, .araddr(reader_araddr),
            .rvalid, .rready, .rlast, .rresp, .rdata,
            .sample_valid, .sample_ready, .sample_data, .sample_last,
            .done_valid, .done_ready, .done_status(reader_status)
        );
    end

    always_ff @(posedge clk) begin
        if (reset || (cmd_valid && cmd_ready))
            done_bytes <= 0;
        else if (sample_valid && sample_ready)
            done_bytes <= done_bytes + 1'b1;
    end
endmodule
