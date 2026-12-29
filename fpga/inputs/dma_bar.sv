`define CENTER_DP13
`define SWITCH13
`define DIST10
`define SYNTHESIS
`define PIPE13
`define PRIMITIVE13
// Single-DWORD BAR0 control completer for the Lattice 32-bit Link 0 TLP port.
// TLP headers transfer most-significant byte first. Payload bytes use
// the host's little-endian memory order directly.
module dma_bar (
    input  wire        clk, rst_n,
    input  wire        rx_valid, rx_sop, rx_eop, rx_bad, rx_bar0,
    input  wire [1:0]  rx_kind,
    input  wire [31:0] rx_data,
    output wire        rx_ready,
    input  wire        tx_ready,
    output wire        tx_valid,
    output reg         tx_sop, tx_eop,
    output reg  [31:0] tx_data,
    output reg  [3:0]  tx_parity,
    output wire        cfg_valid,
    input  wire        cfg_ready, cfg_done,
    input  wire [15:0] cfg_data,
    output reg  [9:0]  bar_addr,
    input  wire [31:0] bar_read_data,
    output wire        bar_write,
    output reg  [31:0] bar_write_data
);
    localparam [3:0] HEADER = 0, REQUESTER = 1, ADDRESS = 2, PAYLOAD = 3,
                     DRAIN = 4, FINISH_RX = 5, CFG_REQ = 6, CFG_RSP = 7, SEND = 8;
    reg [3:0] state;

    // A one-beat RX register keeps decode off the hard-IP output path.
    reg beat_valid, first, last, bad, bar0;
    reg [1:0] kind;
    reg [31:0] beat;
    assign rx_ready = rst_n && state <= DRAIN && !beat_valid;
    always @(posedge clk) begin
        {first, last, bad, bar0, kind, beat} <=
            {rx_sop, rx_eop, rx_bad, rx_bar0, rx_kind, rx_data};
    end

    reg nonposted, read_ok, write_ok, poisoned, have_payload;
    reg packet_bad;
    reg [7:0] tc_attr2;
    reg [1:0] attr_low;
    reg [23:0] requester_and_tag;
    reg full_enable;
    reg [4:0] low_dw_address;
    reg [15:0] completer;
    reg [1:0] tx_word;

    wire [7:0] lower_address = {1'b0, low_dw_address, 2'b00};

    reg [31:0] register_value, next_word;
    always @(posedge clk) register_value <= bar_read_data;
    always @* begin
        case (tx_word)
            2'd0: next_word = {(read_ok && full_enable) ? 8'h01 : 8'h00, {2'b00, attr_low, 4'b0}, tc_attr2,
                               (read_ok && full_enable) ? 8'h4a : 8'h0a};
            2'd1: next_word = {(read_ok && full_enable) ? 8'h04 : 8'h00,
                               (read_ok && full_enable) ? 8'h00 : 8'h20, completer[7:0], completer[15:8]};
            2'd2: next_word = {(read_ok && full_enable) ? lower_address : 8'h00, requester_and_tag};
            2'd3: next_word = register_value;
        endcase
    end
    // Capture hard-IP handshakes before they drive the application state.
    // The accepted flags suppress a second handshake while state catches up.
    reg cfg_pending, cfg_accepted, cfg_done_q, tx_accepted, tx_pending;
    reg [15:0] cfg_data_q;
    assign tx_valid = rst_n && tx_pending && !tx_accepted;
    assign cfg_valid = cfg_pending && !cfg_accepted;
    always @(posedge clk) begin
        cfg_accepted <= cfg_valid && cfg_ready;
        if (!rst_n)                  cfg_pending <= 1'b0;
        else if (state == FINISH_RX) cfg_pending <= nonposted && !packet_bad;
        else if (cfg_accepted)       cfg_pending <= 1'b0;
        cfg_done_q <= cfg_done;
        cfg_data_q <= cfg_data;
        tx_accepted <= tx_valid && tx_ready;
    end

    assign bar_write = rst_n && state == FINISH_RX && write_ok && have_payload &&
                       !poisoned && !packet_bad && full_enable;

    always @(posedge clk) begin
        if (!rst_n) begin
            state <= HEADER;
            beat_valid <= 1'b0;
            tx_pending <= 1'b0;
            tx_sop <= 1'b0;
            tx_eop <= 1'b0;
            tx_data <= 32'b0;
            tx_parity <= 4'b0;
            tx_word <= 2'b0;
        end else begin
            beat_valid <= rx_ready && rx_valid;
            case (state)
                HEADER: if (beat_valid && first && !last) begin
                    nonposted <= kind == 2'd1;
                    // 3DW, one DWORD, no TPH or address translation.
                    read_ok <= bar0 && !beat[22] && kind == 2'd1 && beat[7:0] == 8'h00 &&
                               {beat[17:16], beat[31:24]} == 10'd1 &&
                               !beat[8] && beat[19:18] == 2'b00;
                    write_ok <= bar0 && kind == 2'd0 && beat[7:0] == 8'h40 &&
                                {beat[17:16], beat[31:24]} == 10'd1 &&
                                !beat[8] && beat[19:18] == 2'b00;
                    tc_attr2 <= beat[15:8] & 8'h74;
                    attr_low <= beat[21:20];
                    poisoned <= beat[22];
                    packet_bad <= bad;
                    have_payload <= 1'b0;
                    state <= REQUESTER;
                end
                REQUESTER: if (beat_valid) begin
                    requester_and_tag <= beat[23:0];
                    full_enable <= beat[27:24] == 4'hf;
                    packet_bad <= packet_bad | bad;
                    state <= last ? HEADER : ADDRESS;
                end
                ADDRESS: if (beat_valid) begin
                    bar_addr <= {beat[19:16], beat[31:26]};
                    low_dw_address <= beat[30:26];
                    packet_bad <= packet_bad | bad;
                    if (last) state <= FINISH_RX;
                    else      state <= write_ok ? PAYLOAD : DRAIN;
                end
                PAYLOAD: if (beat_valid) begin
                    bar_write_data <= beat;
                    have_payload <= 1'b1;
                    packet_bad <= packet_bad | bad;
                    state <= last ? FINISH_RX : DRAIN;
                end
                DRAIN: if (beat_valid) begin
                    packet_bad <= packet_bad | bad;
                    if (last) state <= FINISH_RX;
                end
                FINISH_RX: begin
                    // Ignore corrupt packets. Return UR for unsupported NP requests.
                    state <= nonposted && !packet_bad ? CFG_REQ : HEADER;
                end
                CFG_REQ, CFG_RSP: begin
                    if (cfg_done_q && (state == CFG_RSP || cfg_accepted)) begin
                        completer <= cfg_data_q;
                        tx_word <= 2'b0;
                        state <= SEND;
                    end else if (cfg_accepted) begin
                        state <= CFG_RSP;
                    end
                end
                SEND: begin
                    if (!tx_pending) begin
                        tx_data <= next_word;
                        for (integer b = 0; b < 4; b = b + 1)
                            tx_parity[b] <= ^next_word[b*8+:8];
                        tx_sop <= tx_word == 2'd0;
                        tx_eop <= (read_ok && full_enable) ? tx_word == 2'd3 : tx_word == 2'd2;
                        tx_pending <= 1'b1;
                    end else if (tx_accepted) begin
                        tx_pending <= 1'b0;
                        if (tx_eop) state <= HEADER;
                        else        tx_word <= tx_word + 2'd1;
                    end
                end
                default: state <= HEADER;
            endcase
        end
    end
endmodule
