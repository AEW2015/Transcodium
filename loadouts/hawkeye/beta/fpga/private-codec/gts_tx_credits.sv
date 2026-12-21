// SPDX-License-Identifier: MIT
// Absolute credit-limit accounting for the GTS Native AXI-ST interface.
// A zero advertised limit denotes infinite credit. One data credit = 16 B.
module p4v2_gts_tx_credits (
    input wire clk, rst,
    input wire update_valid,
    input wire [18:0] update_data,
    input wire take,
    input wire [1:0] kind,       // 0: posted write, 1: MRd, 2: completion
    input wire [6:0] data_units,
    output reg write_ok, read_ok, completion_ok,
    input wire [6:0] write_units
);
    reg [15:0] limit [0:6];
    reg [15:0] used [0:6];
    reg [6:0] seen, infinite;
    wire [15:0] ph = limit[0] - used[0];
    wire [15:0] nh = limit[1] - used[1];
    wire [15:0] ch = limit[2] - used[2];
    wire [15:0] pd = limit[4] - used[4];
    wire [15:0] cd = limit[6] - used[6];
    wire write_available = seen[0] && seen[4] &&
        (infinite[0] || ph != 0) && (infinite[4] || pd >= {9'b0,write_units});
    wire read_available = seen[1] && (infinite[1] || nh != 0);
    // BAR0 reads are one DWORD; UR completions require no data credit, but
    // reserving one even for UR is conservative and avoids a second path.
    wire completion_available = seen[2] && seen[6] &&
        (infinite[2] || ch != 0) && (infinite[6] || cd != 0);
    integer i;
    always @(posedge clk) begin
        if (rst) begin
            seen <= 0;
            infinite <= 0;
            write_ok <= 0; read_ok <= 0; completion_ok <= 0;
            for (i=0;i<7;i=i+1) begin limit[i] <= 0; used[i] <= 0; end
        end else begin
            // The shortest Native packet has two header beats. The scheduler
            // cannot select another packet until at least two cycles after
            // take, so this registered result includes its consumption.
            write_ok <= write_available;
            read_ok <= read_available;
            completion_ok <= completion_available;
            if (update_valid && update_data[18:16] != 3 && update_data[18:16] != 7) begin
                limit[update_data[18:16]] <= update_data[15:0];
                seen[update_data[18:16]] <= 1;
                // Infinite/finite is established by InitFC and does not change
                // until link reset. A later finite counter wrap through zero
                // must not turn a finite class into an infinite one.
                if (!seen[update_data[18:16]])
                    infinite[update_data[18:16]] <= update_data[15:0] == 0;
            end
            if (take) begin
                case (kind)
                    0: begin used[0] <= used[0]+1'b1; used[4] <= used[4]+{9'b0,data_units}; end
                    1: used[1] <= used[1]+1'b1;
                    2: begin used[2] <= used[2]+1'b1; used[6] <= used[6]+{9'b0,data_units}; end
                    default: ;
                endcase
            end
        end
    end
endmodule
