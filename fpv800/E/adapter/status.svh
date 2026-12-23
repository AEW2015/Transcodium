    // Capture one complete AXI-domain observation per successful generation.
    // A packet is immutable until accepted. The host reads it after DMA DONE
    // and before another command. Generation zero denotes no completed frame.
    wire [255:0] ddr_snapshot, stats_out;
    wire stats_reset_n = ddr_reset_n && rst_n;
    reg [255:0] ddr_latched, ddr_sent;
    wire stats_valid, stats_ready;
    reg pending_stats;
    always @(posedge axi_clk or negedge stats_reset_n)
        if (!stats_reset_n) begin
            ddr_sent <= 0;
            pending_stats <= 0;
        end else if (!pending_stats) begin
            if (ddr_snapshot[31:0] != ddr_sent[31:0]) begin
                pending_stats <= 1;
                ddr_sent <= ddr_snapshot;
            end
        end else if (stats_ready) pending_stats <= 0;
    stream_cdc #(.WIDTH(256),.ADDRESS_BITS(2)) ddr_stats (
        .reset_n(stats_reset_n),.source_clk(axi_clk),.source_valid(pending_stats),
        .source_data(ddr_sent),.source_ready(stats_ready),
        .sink_clk(clk),.sink_valid(stats_valid),.sink_ready(1'b1),.sink_data(stats_out));
    always @(posedge clk or negedge stats_reset_n)
        if (!stats_reset_n) ddr_latched <= 0;
        else if (stats_valid) ddr_latched <= stats_out;
