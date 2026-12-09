// Place scaled Y, Cb and Cr pairs into one 1080p NV12 byte-addressed raster.
module i420_hd_nv12_scatter (
    input logic clk, reset, start,
    input logic in_valid, in_last,
    output logic in_ready,
    input logic [15:0] in_pixels,
    output logic out_valid, out_last,
    input logic out_ready,
    output logic [21:0] out_address,
    output logic [31:0] out_data,
    output logic [3:0] out_strb,
    output logic error
);
    localparam logic [21:0] Y_BYTES = 1920 * 1080;
    localparam logic [21:0] FRAME_BYTES = (1920 * 1080 * 3) / 2;
    typedef enum logic [1:0] {LSB_Y, CB, CR, IDLE} phase_t;
    phase_t phase;
    logic [21:0] position;
    wire final_pair = phase == CR && position == FRAME_BYTES - 22'd4;
    wire accepted = out_valid && out_ready;

    assign in_ready = !reset && phase != IDLE && out_ready;
    assign out_valid = !reset && phase != IDLE && in_valid;
    assign out_last = out_valid && final_pair && in_last;
    assign out_address = {position[21:2], 2'b00};

    always_comb begin
        case (phase)
            LSB_Y: begin
                out_data = position[1] ? {in_pixels, 16'b0} : {16'b0, in_pixels};
                out_strb = position[1] ? 4'b1100 : 4'b0011;
            end
            CB: begin
                out_data = {8'b0, in_pixels[15:8], 8'b0, in_pixels[7:0]};
                out_strb = 4'b0101;
            end
            CR: begin
                out_data = {in_pixels[15:8], 8'b0, in_pixels[7:0], 8'b0};
                out_strb = 4'b1010;
            end
            default: begin
                out_data = 0;
                out_strb = 0;
            end
        endcase
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            phase <= IDLE;
            error <= 0;
        end else if (start) begin
            phase <= LSB_Y;
            position <= 0;
            error <= 0;
        end else if (accepted) begin
            if (in_last != final_pair) error <= 1;
            if (in_last || final_pair) phase <= IDLE;
            else if (phase == LSB_Y && position == Y_BYTES - 22'd2) begin
                phase <= CB;
                position <= Y_BYTES;
            end else if (phase == CB && position == FRAME_BYTES - 22'd4) begin
                phase <= CR;
                position <= Y_BYTES;
            end else position <= position + (phase == LSB_Y ? 22'd2 : 22'd4);
        end
    end
endmodule
