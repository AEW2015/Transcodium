`timescale 1ns/1ps
// Fabric stream crossing for the playback interface. Hold both sides in
// reset after drain, and release reset with both clocks running. Timing
// constraints must bound each Gray bus and the bundled memory read path.
module result_cdc #(
    parameter int WIDTH = 32,
    parameter int ADDRESS_BITS = 4
) (
    input  logic reset_n,
    input  logic source_clk, source_valid,
    input  logic [WIDTH-1:0] source_data,
    output logic source_ready,
    input  logic sink_clk, sink_ready,
    output logic sink_valid,
    output logic [WIDTH-1:0] sink_data
);
    localparam int P = ADDRESS_BITS + 1;
    localparam logic [P-1:0] FULL_MASK = {2'b11,{(P-2){1'b0}}};
    (* syn_ramstyle="distributed" *) logic [WIDTH-1:0] data [0:(1 << ADDRESS_BITS)-1];
    logic [P-1:0] write_ptr, read_ptr, write_gray, read_gray;
    (* async_reg = "true", syn_preserve = 1 *) logic [P-1:0] read_meta, read_sync;
    (* async_reg = "true", syn_preserve = 1 *) logic [P-1:0] write_meta, write_sync;
    (* async_reg = "true", syn_preserve = 1 *) logic [1:0] source_release, sink_release;
    (* async_reg = "true", syn_preserve = 1 *) logic [1:0] source_seen, sink_seen;
    logic buffered;

    wire source_live = source_release[1] && sink_seen[1];
    wire sink_live = sink_release[1] && source_seen[1];
    wire [P-1:0] next_write = write_ptr + 1'b1;
    wire [P-1:0] next_read = read_ptr + 1'b1;
    wire empty = read_gray == write_sync;
    // The local release flops already hold both handshakes inactive on
    // reset. Keep the shared reset out of each domain's data/control cone.
    assign source_ready = source_live && write_gray != (read_sync ^ FULL_MASK);
    assign sink_valid = sink_live && buffered;

    always_ff @(posedge source_clk or negedge reset_n) begin
        if (!reset_n) source_release <= 0;
        else source_release <= {source_release[0],1'b1};
    end
    always_ff @(posedge sink_clk or negedge reset_n) begin
        if (!reset_n) sink_release <= 0;
        else sink_release <= {sink_release[0],1'b1};
    end
    always_ff @(posedge source_clk or negedge source_release[1]) begin
        if (!source_release[1]) begin
            sink_seen <= 0;
            read_meta <= 0;
            read_sync <= 0;
            write_ptr <= 0;
            write_gray <= 0;
        end else begin
            sink_seen <= {sink_seen[0],sink_release[1]};
            read_meta <= read_gray;
            read_sync <= read_meta;
            if (source_ready && source_valid) begin
                write_ptr <= next_write;
                write_gray <= next_write ^ (next_write >> 1);
            end
        end
    end
    always_ff @(posedge source_clk)
        if (source_ready && source_valid) data[write_ptr[ADDRESS_BITS-1:0]] <= source_data;

    wire pop = sink_live && (!buffered || sink_ready);
    always_ff @(posedge sink_clk or negedge sink_release[1]) begin
        if (!sink_release[1]) begin
            source_seen <= 0;
            write_meta <= 0;
            write_sync <= 0;
            read_ptr <= 0;
            read_gray <= 0;
            buffered <= 0;
        end else begin
            source_seen <= {source_seen[0],source_release[1]};
            write_meta <= write_gray;
            write_sync <= write_meta;
            if (pop) begin
                buffered <= !empty;
                if (!empty) begin
                    read_ptr <= next_read;
                    read_gray <= next_read ^ (next_read >> 1);
                end
            end
        end
    end
    always_ff @(posedge sink_clk)
        // While empty this word is invalid. Keep the write-pointer
        // comparator out of the high-fanout word enable. Hold on stalls.
        if (pop) sink_data <= data[read_ptr[ADDRESS_BITS-1:0]];
endmodule
