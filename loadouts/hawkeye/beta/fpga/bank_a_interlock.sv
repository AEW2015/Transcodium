// A configured image admits a single Bank A session. Each endpoint arms
// once, then captures loss even if its clock stops. Reconfiguration is the
// only way to obtain a new session.
module p4_bank_a_endpoint (
    input logic clk, healthy,
    output logic live = 0,
    output logic armed = 0
);
    (* preserve, dont_retime, altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [1:0] release_sync = 0;
    always_ff @(posedge clk or negedge healthy) begin
        if (!healthy) release_sync <= 0;
        else release_sync <= {release_sync[0], 1'b1};
    end
    wire start = release_sync[1] && !armed;
    always_ff @(posedge clk) begin
        if (start) armed <= 1;
    end
    always_ff @(posedge clk or negedge healthy) begin
        if (!healthy) live <= 0;
        else if (start) live <= 1;
    end
endmodule

module p4_bank_a_peer (
    input logic clk, peer_live,
    output logic ready
);
    (* preserve, dont_retime, altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [1:0] sync = 0;
    // The endpoint captures loss even while its clock is stopped. Sample
    // the held state as data so an off-domain fault cannot change a local
    // ready/valid handshake between local clock edges.
    always_ff @(posedge clk)
        sync <= {sync[0], peer_live};
    assign ready = sync[1];
endmodule

module p4_bank_a_interlock (
    input logic core_clk, control_clk, memory_clk,
    input logic core_reset_n, control_reset_n,
    input logic memory_reset_n, memory_ready, memory_fault,
    output logic core_admit, control_admit, memory_admit,
    output logic control_quarantined, core_quarantined
);
    logic core_live, control_live, memory_live;
    logic control_session = 0, core_session = 0;
    logic core_seen_self, control_seen_self, memory_seen_self;
    logic core_seen_control, core_seen_memory;
    logic control_seen_core, control_seen_memory;
    logic memory_seen_core, memory_seen_control;
    p4_bank_a_endpoint core_endpoint (.clk(core_clk), .healthy(core_reset_n),
        .live(core_live), .armed());
    p4_bank_a_endpoint control_endpoint (.clk(control_clk), .healthy(control_reset_n),
        .live(control_live), .armed());
    p4_bank_a_endpoint memory_endpoint (.clk(memory_clk),
        .healthy(memory_reset_n && memory_ready && !memory_fault),
        .live(memory_live), .armed());

    p4_bank_a_peer core_from_control (.clk(core_clk), .peer_live(control_live), .ready(core_seen_control));
    p4_bank_a_peer core_from_memory (.clk(core_clk), .peer_live(memory_live), .ready(core_seen_memory));
    p4_bank_a_peer control_from_core (.clk(control_clk), .peer_live(core_live), .ready(control_seen_core));
    p4_bank_a_peer control_from_memory (.clk(control_clk), .peer_live(memory_live), .ready(control_seen_memory));
    p4_bank_a_peer memory_from_core (.clk(memory_clk), .peer_live(core_live), .ready(memory_seen_core));
    p4_bank_a_peer memory_from_control (.clk(memory_clk), .peer_live(control_live), .ready(memory_seen_control));

    p4_bank_a_peer core_from_core (.clk(core_clk), .peer_live(core_live), .ready(core_seen_self));
    p4_bank_a_peer control_from_control (.clk(control_clk), .peer_live(control_live), .ready(control_seen_self));
    p4_bank_a_peer memory_from_memory (.clk(memory_clk), .peer_live(memory_live), .ready(memory_seen_self));

    assign core_admit = core_seen_self && core_seen_control && core_seen_memory;
    assign control_admit = control_seen_self && control_seen_core && control_seen_memory;
    assign memory_admit = memory_seen_self && memory_seen_core && memory_seen_control;
    always_ff @(posedge control_clk) begin
        if (control_admit) control_session <= 1;
    end
    always_ff @(posedge core_clk) begin
        if (core_admit) core_session <= 1;
    end
    assign control_quarantined = control_session && !control_admit;
    assign core_quarantined = core_session && !core_admit;
endmodule
