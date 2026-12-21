package hawkeye_frame_pkg;
    typedef struct packed {
        logic [31:0] persona_epoch;
        logic [31:0] stream_epoch;
        logic [31:0] sequence_id;
    } frame_tag_t;

    typedef struct packed {
        frame_tag_t tag;
        logic [31:0] input_buffer;
        logic [31:0] output_buffer;
        logic [63:0] input_address;
        logic [63:0] output_address;
        logic [31:0] input_length;
        logic [31:0] output_capacity;
        logic [63:0] pts;
        logic [63:0] dts;
        logic random_access;
        logic eos;
    } frame_command_t;

    typedef struct packed {
        frame_tag_t tag;
        logic [31:0] output_length;
        logic [7:0] status;
        logic keyframe;
    } persona_result_t;

    typedef struct packed {
        frame_tag_t tag;
        logic [31:0] output_buffer;
        logic [31:0] output_length;
        logic [63:0] pts;
        logic [63:0] dts;
        logic [7:0] status;
        logic keyframe;
    } frame_completion_t;

    localparam logic [7:0] FRAME_OK = 8'h00;
    localparam logic [7:0] STALE_COMMAND = 8'he0;
    localparam logic [7:0] BAD_BUFFER = 8'he1;
    localparam logic [7:0] NEED_RANDOM_ACCESS = 8'he2;
    localparam logic [7:0] BAD_RESULT = 8'he3;
endpackage
