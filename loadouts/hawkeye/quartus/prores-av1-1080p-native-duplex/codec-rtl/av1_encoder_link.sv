interface av1_encoder_link;
    logic request, grant;
    logic pixel_valid, pixel_ready;
    logic [255:0] pixels;
    logic byte_valid, byte_ready, byte_last;
    logic [7:0] byte_data;
    logic publish, publish_ready, publish_ok;
    logic abort_frame, reset_context, error;

    modport lane (
        output request, pixel_valid, pixels, byte_ready, publish, publish_ok, abort_frame, reset_context,
        input grant, pixel_ready, byte_valid, byte_last, byte_data, publish_ready, error
    );
    modport core (
        input request, pixel_valid, pixels, byte_ready, publish, publish_ok, abort_frame, reset_context,
        output grant, pixel_ready, byte_valid, byte_last, byte_data, publish_ready, error
    );
endinterface
