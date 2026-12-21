`timescale 1ns/1ps
// One instance per logical output. Budgets count entropy tile bytes only.
module av1_rate_control #(
    parameter int PROFILE = 0,  // 0=8, 1=6, 2=4, 3=2 Mbps
    parameter int STEP_OVERRIDE = 0,
    parameter int CHECKPOINT_BLOCKS = 510  // 1/16 of padded 1080p
) (
    input logic clk, reset,
    input logic frame_start, enable, keyframe, force_minimal,
    input logic [19:0] tile_budget,
    input logic block_dispatch, block_last, byte_transfer,
    output logic [3:0] rate_diagonal
);
    // The error is in 1/32 bytes. Start with a small lead to avoid
    // overspending at the end. Recompute proportional control each block.
    localparam int STEP = STEP_OVERRIDE!=0 ? STEP_OVERRIDE : PROFILE==0 ? 313 : PROFILE==1 ? 156 : PROFILE==2 ? 234 : 186;
    // The 540p pilot keeps a gentler pressure response. One strength
    // step spans 128 excess bytes there and 64 on the other lanes.
    localparam int STRENGTH_SHIFT = PROFILE == 3 ? 12 : 11;
    localparam logic signed [25:0] STRENGTH_SATURATION = 26'sd14 <<< STRENGTH_SHIFT;
    (* syn_preserve=1, syn_keep=1 *) logic [19:0] actual;
    logic [24:0] target;
    logic signed [25:0] excess;
    logic [3:0] strength;
    assign rate_diagonal = force_minimal || actual>=tile_budget ? 4'd15 : strength;
    always_ff @(posedge clk) begin
        if(reset || frame_start) begin
            actual<=0; target<=0; strength<=0; excess<=0;
        end else begin
            if(byte_transfer) actual<=actual+1'b1;
            if(block_dispatch) target<=target+STEP;
            excess<=$signed({1'b0,actual,5'b0}) - $signed({1'b0,target});
            strength <= excess[25] ? 4'd0 :
                        excess >= STRENGTH_SATURATION ? 4'd14 :
                        excess[STRENGTH_SHIFT+3:STRENGTH_SHIFT];
        end
    end
endmodule
