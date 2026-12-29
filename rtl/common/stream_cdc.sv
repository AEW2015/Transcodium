`timescale 1ns/1ps
// Fabric stream crossing for the playback interface. Hold both sides in
// reset after drain, and release reset with both clocks running. Timing
// constraints must bound each Gray bus and the bundled memory read path.
module stream_cdc #(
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
    logic [WIDTH-1:0] data [0:(1 << ADDRESS_BITS)-1];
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
    // Compare the two possible post-transfer pointers in parallel.
    // Only the synchronized read pointer can release a full FIFO.
    logic full_q;
    logic [P-1:0] inc_gray;
    wire [P-1:0] second_write = write_ptr + P'(2);
    wire take = source_ready && source_valid;
    assign source_ready = source_live && !full_q;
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
        end else begin
            sink_seen <= {sink_seen[0],sink_release[1]};
            read_meta <= read_gray;
            read_sync <= read_meta;
        end
    end

    if (WIDTH == 33 && ADDRESS_BITS == 10) begin : pixel_write
        logic [P-1:0] admitted_gray;
        logic staged_valid;
        logic [ADDRESS_BITS-1:0] staged_address;
        logic [WIDTH-1:0] staged_data;

        always_ff @(posedge source_clk or negedge source_release[1]) begin
            if (!source_release[1]) begin
                write_ptr <= 0;
                admitted_gray <= 0;
                write_gray <= 0;
                inc_gray <= 1;
                full_q <= 0;
                staged_valid <= 0;
            end else begin
                // Admission reserves the RAM slot, including the beat in the
                // stage. Every occupied stage can write on the next edge.
                full_q <= take ? inc_gray == (read_sync ^ FULL_MASK)
                               : admitted_gray == (read_sync ^ FULL_MASK);
                if (take) begin
                    inc_gray <= second_write ^ (second_write >> 1);
                    write_ptr <= next_write;
                    admitted_gray <= inc_gray;
                end
                staged_valid <= take;
                // admitted_gray differs from write_gray only while the stage
                // holds a beat. Publish it on that beat's RAM write edge.
                write_gray <= admitted_gray;
            end
        end
        always_ff @(posedge source_clk) begin
            // Only staged_valid qualifies these registers. Independent
            // capture keeps the admission handshake off the RAM inputs.
            staged_address <= write_ptr[ADDRESS_BITS-1:0];
            staged_data <= source_data;
            if (staged_valid) data[staged_address] <= staged_data;
        end
    end else begin : direct_write
        always_ff @(posedge source_clk or negedge source_release[1]) begin
            if (!source_release[1]) begin
                write_ptr <= 0;
                write_gray <= 0;
                inc_gray <= 1;
                full_q <= 0;
            end else begin
                full_q <= take ? inc_gray == (read_sync ^ FULL_MASK)
                               : write_gray == (read_sync ^ FULL_MASK);
                if (take) begin
                    inc_gray <= second_write ^ (second_write >> 1);
                    write_ptr <= next_write;
                    write_gray <= inc_gray;
                end
            end
        end
        always_ff @(posedge source_clk)
            if (source_ready && source_valid) data[write_ptr[ADDRESS_BITS-1:0]] <= source_data;
    end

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
        if (pop && !empty) sink_data <= data[read_ptr[ADDRESS_BITS-1:0]];
endmodule
