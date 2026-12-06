// One constant reconstructed sample per plane and unsplit 32x32 intra CTU.
// RAM is scratch for one fully validated IDR. Published P references remain external.
module hevc_ctu_color_map #(
    parameter int WIDTH=128, HEIGHT=64, PIXELS_PER_BEAT=4,
    localparam int COLUMNS=WIDTH/32, COUNT=COLUMNS*((HEIGHT+31)/32),
    localparam int AW=COUNT>1 ? $clog2(COUNT) : 1,
    localparam int XW=COLUMNS>1 ? $clog2(COLUMNS) : 1
)(
    input logic clk, begin_picture, begin_ctu, store_ctu, prime_output, consume_pixel,
    input logic [AW-1:0] ctu_index,
    input logic [XW-1:0] ctu_x,
    input logic [23:0] reconstructed,
    input logic [5:0] luma_mode, chroma_mode,
    output logic [23:0] prediction,
    output logic prediction_supported,
    output logic [23:0] output_tuple,
    output logic [$clog2(WIDTH)-1:0] sample_x,
    output logic [$clog2(HEIGHT)-1:0] sample_y,
    output logic sample_chroma,
    output logic [7:0] output_sample
);
    logic [23:0] ram[COUNT], q, top_color, right_color, left_color, corner_color;
    logic [1:0] read_phase;
    logic [AW-1:0] read_addr, display_base, next_base;
    logic [1:0] plane, next_plane;
    logic [$clog2(WIDTH)-1:0] display_x, next_x;
    logic [$clog2(HEIGHT)-1:0] display_y, next_y;
    wire has_top=int'(ctu_index)>=COLUMNS;
    wire has_left=ctu_x!=0;
    wire has_right=int'(ctu_x)<COLUMNS-1;

    always_comb begin
        next_x=display_x+$bits(next_x)'(PIXELS_PER_BEAT);
        next_y=display_y;
        next_base=display_base;
        next_plane=plane;
        if(int'(display_x)==(plane==0 ? WIDTH : WIDTH/2)-PIXELS_PER_BEAT) begin
            next_x=0;
            next_y=display_y+1'b1;
            if((plane==0 && display_y[4:0]==31) || (plane!=0 && display_y[3:0]==15))
                next_base=display_base+AW'(COLUMNS);
            if(int'(display_y)==(plane==0 ? HEIGHT : HEIGHT/2)-1) begin
                next_y=0;
                next_base=0;
                next_plane=plane+1'b1;
            end
        end
        // The output sequencer fetches the word for the next transfer.
        read_addr=0;
        if(begin_ctu && has_top) read_addr=ctu_index-AW'(COLUMNS);
        else if(read_phase[0] && has_top)
            read_addr=ctu_index-AW'(COLUMNS)+AW'(has_right);
        else if(consume_pixel && next_plane<3)
            read_addr=next_base+AW'(int'(next_x) >> (next_plane==0 ? 5 : 4));
    end
    always_ff @(posedge clk) begin
        if(store_ctu) begin
            ram[ctu_index]<=reconstructed;
            left_color<=reconstructed;
            corner_color<=top_color;
        end
        if(begin_ctu || read_phase[0] || prime_output || consume_pixel) q<=ram[read_addr];
        read_phase<=begin_picture ? 2'b0 : {read_phase[0],begin_ctu};
        if(read_phase[0]) top_color<=q;
        if(read_phase[1]) right_color<=q;
        if(prime_output) begin display_x<=0;display_y<=0;display_base<=0;plane<=0;end
        else if(consume_pixel) begin display_x<=next_x;display_y<=next_y;display_base<=next_base;plane<=next_plane;end
    end
    assign output_tuple=q;
    assign sample_x=display_x;
    assign sample_y=display_y;
    assign sample_chroma=plane!=0;
    assign output_sample=q[plane*8 +: 8];

    logic [2:0] supported;
    for(genvar p=0;p<3;p++) begin : predictor
        wire [5:0] mode=p==0 ? luma_mode : chroma_mode;
        wire [7:0] top=has_top ? top_color[p*8 +: 8] : (has_left ? left_color[p*8 +: 8] : 8'd128);
        wire [7:0] left=has_left ? left_color[p*8 +: 8] : top;
        wire [7:0] corner=has_left && has_top ? corner_color[p*8 +: 8] : top;
        wire [7:0] upper_right=has_top && has_right ? right_color[p*8 +: 8] : top;
        wire uniform_edges=(left==top && corner==top && upper_right==top);
        // At 32x32 luma and 16x16 chroma, DC/H/V have constant output
        // for constant top/left edges. Neither size uses luma boundary filtering here.
        wire [8:0] rounded_sum={1'b0,left}+{1'b0,top}+9'd1;
        // Positive angles sample only their primary side. At angles 2/34
        // the first accessed reference is index two, beyond the weak
        // filter's corner tap. Strong smoothing can still span the whole
        // reference edge; apply its 8-bit, 32x32 enable thresholds.
        wire signed [10:0] corner_delta=$signed({3'b0,corner})-$signed({3'b0,left});
        wire signed [10:0] top_curve=$signed({3'b0,corner})+$signed({3'b0,upper_right})-
                                        $signed({2'b0,top,1'b0});
        wire strong_possible=(corner_delta> -8 && corner_delta<8 && top_curve> -8 && top_curve<8);
        wire from_left=(mode>=2 && mode<=9) &&
            (p!=0 || left==corner || (mode==2 && !strong_possible));
        wire from_above=(mode>=27 && mode<=34) && top==upper_right &&
            (p!=0 || top==corner || (mode==34 && !strong_possible));
        assign prediction[p*8 +: 8]=mode==1 ? rounded_sum[8:1] : (mode==10 || from_left) ? left : top;
        assign supported[p]=uniform_edges || mode==1 || mode==10 || mode==26 || from_left || from_above;
    end
    assign prediction_supported=&supported;
endmodule
