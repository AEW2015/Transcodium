// Two RGB pixels per cycle to BT.709 limited range YUYV.
// The demosaic core orders components G, B, R within each pixel.
(* use_dsp = "no" *) module rgb_yuyv (
    input wire clk,
    input wire valid,
    input wire sof,
    input wire eol,
    input wire [71:0] rgb,
    input wire [23:0] white_balance,
    output reg word_valid=0,
    output reg word_sof=0,
    output reg word_eol=0,
    output wire [31:0] word_data
);
    function automatic [7:0] gain(input [11:0] channel, input [7:0] scale);
        reg [15:0] product;
        begin
            product = channel[11:4] * scale + 16'd32;
            gain = product > 16'd16383 ? 8'hff : product[13:6];
        end
    endfunction

    reg [7:0] r0, g0, b0, r1, g1, b1;
    reg valid1=0, sof1=0, eol1=0, valid2=0, sof2=0, eol2=0;
    reg signed [18:0] y0, y1, cb, cr;
    reg [7:0] byte_y0, byte_y1, byte_cb, byte_cr;
    wire signed [18:0] sum_red = $signed({1'b0,r0}) + $signed({1'b0,r1});
    wire signed [18:0] sum_green = $signed({1'b0,g0}) + $signed({1'b0,g1});
    wire signed [18:0] sum_blue = $signed({1'b0,b0}) + $signed({1'b0,b1});

    function automatic [7:0] clip(input signed [18:0] value, input [7:0] upper);
        if (value < 16) clip = 16;
        else if (value > $signed({1'b0,upper})) clip = upper;
        else clip = value[7:0];
    endfunction

    always @(posedge clk) begin
        {valid1,sof1,eol1} <= {valid,sof,eol};
        {valid2,sof2,eol2} <= {valid1,sof1,eol1};
        {word_valid,word_sof,word_eol} <= {valid2,sof2,eol2};
        g0 <= gain(rgb[11:0],   white_balance[15:8]);
        b0 <= gain(rgb[23:12],  white_balance[23:16]);
        r0 <= gain(rgb[35:24],  white_balance[7:0]);
        g1 <= gain(rgb[47:36],  white_balance[15:8]);
        b1 <= gain(rgb[59:48],  white_balance[23:16]);
        r1 <= gain(rgb[71:60],  white_balance[7:0]);
        y0 <= 47 * $signed({1'b0,r0}) + 157 * $signed({1'b0,g0}) + 16 * $signed({1'b0,b0});
        y1 <= 47 * $signed({1'b0,r1}) + 157 * $signed({1'b0,g1}) + 16 * $signed({1'b0,b1});
        cb <= -26 * sum_red - 86 * sum_green + 112 * sum_blue;
        cr <= 112 * sum_red - 102 * sum_green - 10 * sum_blue;
        byte_y0 <= clip(((y0 + 128) >>> 8) + 16, 235);
        byte_y1 <= clip(((y1 + 128) >>> 8) + 16, 235);
        byte_cb <= clip(((cb + 256) >>> 9) + 128, 240);
        byte_cr <= clip(((cr + 256) >>> 9) + 128, 240);
    end
    assign word_data = {byte_cr,byte_y1,byte_cb,byte_y0};
endmodule
