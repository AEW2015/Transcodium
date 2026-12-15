    // Budget one full-resolution Y + U + V coding unit at each luma start.
    // Memory, transform, reconstruction and entropy stalls all spend credit.
    // Keep the ledger local and saturating so blanking never earns cycles.
    localparam int BLOCK_CLOCKS = 595;
    // A bias of 16,384 carries debt from dense blocks to the following
    // units. No detail is selected while paying off a previous overrun.
    logic [14:0] balance;
    wire [13:0] credit = balance[14] ? balance[13:0] : 14'd0;
    logic [3:0] priority_seen;
    wire [3:0] strength [0:7];
    for (genvar i=0;i<8;i++) begin : detail
        wire signed [9:0] delta = 10'(residual_q[i]) - 10'(first_residual);
        assign strength[i] = {delta[9:6] != {4{delta[5]}},
                              delta[9:5] != {5{delta[4]}},
                              delta[9:4] != {6{delta[3]}},
                              delta[9:3] != {7{delta[2]}}};
    end
    logic allow_detail;
    always_ff @(posedge clk) begin
        if (reset) balance <= 15'd26384;
        else if (state == IDLE && start_valid && !chroma) begin
            if (source_address[21:0] == 0) balance <= 15'd26384;
            else if (balance > 15'(32768-BLOCK_CLOCKS)) balance <= 15'd32767;
            else balance <= balance + 15'(BLOCK_CLOCKS-1);
        end else if (balance != 0) balance <= balance - 1'b1;
        if (state == IDLE) priority_seen <= 0;
        else if (compare_valid)
            priority_seen <= priority_seen | strength[0] | strength[1] | strength[2] | strength[3] |
                              strength[4] | strength[5] | strength[6] | strength[7];
        allow_detail <= chroma ? (credit >= 12500 || (credit >= 10500 && priority_seen[3])) :
                        (credit >= 9000 || (credit >= 7200 && priority_seen[0]) ||
                         (credit >= 5400 && priority_seen[1]) || (credit >= 3600 && priority_seen[2]) ||
                         (credit >= 1800 && priority_seen[3]));
    end
