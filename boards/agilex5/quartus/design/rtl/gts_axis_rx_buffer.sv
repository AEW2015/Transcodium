// SPDX-License-Identifier: MIT
// Two entries keep tready dependent only on registered occupancy.
module gts_axis_rx_buffer (
    input wire clk, rst,
    input wire [127:0] in_data,
    input wire [15:0] in_keep,
    input wire in_last, in_valid,
    output wire in_ready,
    output wire [127:0] out_data,
    output wire [15:0] out_keep,
    output wire out_last, out_valid,
    input wire out_ready
);
    (* ramstyle = "logic" *) reg [144:0] mem [0:1];
    reg rd, wr;
    reg [1:0] count;
    wire push = in_ready && in_valid;
    wire pop = out_ready && out_valid;
    assign in_ready = count != 2;
    assign out_valid = count != 0;
    assign {out_last,out_keep,out_data} = mem[rd];
    always @(posedge clk) begin
        if (rst) begin rd <= 0; wr <= 0; count <= 0; end
        else begin
            if (push) begin mem[wr] <= {in_last,in_keep,in_data}; wr <= ~wr; end
            if (pop) rd <= ~rd;
            case ({push,pop})
                2'b10: count <= count+1'b1;
                2'b01: count <= count-1'b1;
                default: ;
            endcase
        end
    end
endmodule
