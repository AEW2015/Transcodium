// Add the fixed 1080p q120 temporal delimiter and sequence header to a Frame OBU.
module av1_camera_packet_prefix (
    input  logic clk, rst,
    input  logic start_valid,
    output logic start_ready,
    input  logic frame_valid,
    output logic frame_ready,
    input  logic [7:0] frame_byte,
    input  logic frame_last,
    output logic out_valid,
    input  logic out_ready,
    output logic [7:0] out_byte,
    output logic out_last
);
    localparam int PREFIX_BYTES = 15;
    localparam logic [PREFIX_BYTES*8-1:0] PREFIX = 120'h1200_0a0b00000042abbfc373ffe001;
    localparam logic [3:0] LAST_PREFIX = 4'(PREFIX_BYTES - 1);
    typedef enum logic [1:0] {IDLE, HEADER, FRAME} state_t;
    state_t state;
    logic [3:0] position;

    assign start_ready = !rst && state == IDLE;
    assign frame_ready = !rst && state == FRAME && out_ready;
    assign out_valid = !rst && (state == HEADER || (state == FRAME && frame_valid));
    assign out_byte = state == HEADER ? PREFIX[(LAST_PREFIX - position)*8 +: 8] : frame_byte;
    assign out_last = !rst && state == FRAME && frame_valid && frame_last;

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
            position <= 0;
        end else case (state)
            IDLE: if (start_valid) begin
                state <= HEADER;
                position <= 0;
            end
            HEADER: if (out_ready) begin
                if (position == LAST_PREFIX) state <= FRAME;
                else position <= position + 1'b1;
            end
            FRAME: if (frame_valid && frame_last && out_ready) state <= IDLE;
            default: state <= IDLE;
        endcase
    end
endmodule
