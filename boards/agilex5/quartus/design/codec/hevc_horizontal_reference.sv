// Read consecutive visible planar bytes for an integer horizontal L0 vector.
// The address points to the first input lane; edge lanes replicate the nearest
// picture sample. Both addresses and the returned lanes are held by pixel_ready.
module hevc_horizontal_reference #(
    parameter int WIDTH=128, HEIGHT=64, LANES=4,
    localparam int AW=$clog2(WIDTH*HEIGHT*3/2),
    localparam int CW=$clog2(WIDTH)+2>12 ? $clog2(WIDTH)+2 : 12
)(
    input logic active, chroma,
    input logic [AW-1:0] pixel_addr,
    input logic [$clog2(WIDTH)-1:0] pixel_x,
    input logic signed [10:0] mv_quarter,
    output logic [AW-1:0] ref_addr,
    input logic [8*LANES-1:0] ref_sample,
    output logic [8*LANES-1:0] samples
);
    wire signed [CW-1:0] delta=CW'(mv_quarter) >>> (chroma ? 3 : 2);
    wire signed [CW-1:0] desired=CW'($signed({1'b0,pixel_x}))+delta;
    wire signed [CW-1:0] last_start=chroma ? CW'(WIDTH/2-LANES) : CW'(WIDTH-LANES);
    wire signed [CW-1:0] bounded=desired<0 ? '0 : (desired>last_start ? last_start : desired);
    assign ref_addr=active ? pixel_addr-AW'(pixel_x)+AW'($unsigned(bounded)) : pixel_addr;
    for(genvar k=0;k<LANES;k++) begin : source_lane
        wire signed [CW-1:0] source=desired-bounded+CW'(k);
        wire [1:0] index=source<0 ? 2'd0 : (source>=CW'(LANES) ? 2'(LANES-1) : 2'(source));
        assign samples[k*8 +: 8]=active ? ref_sample[index*8 +: 8] : ref_sample[k*8 +: 8];
    end
endmodule
