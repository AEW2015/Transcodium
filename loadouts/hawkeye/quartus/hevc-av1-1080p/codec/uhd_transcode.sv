// The flat profile keeps one reference value per plane. The spatial CTU
// profile consumes a previous committed 32-bit planar beat at external_ref_addr.
module uhd_transcode #(
    parameter int PLANAR_BYTES=4,
    parameter bit SPATIAL_CTU=0,
    parameter bit INTEGER_MOTION=0,
    parameter bit ENABLE_BOTTOM_LUMA_AC=0
) (
    input logic clk, rst,
    input logic s_valid, s_last,
    input logic [7:0] s_data,
    output logic s_ready,
    output logic byte_valid, byte_last,
    input logic byte_ready,
    output logic [7:0] byte_data,
    output logic done_valid,
    input logic done_ready,
    output logic [7:0] status,
    input logic [8:0] recon_sb,
    output logic [7:0] recon_y, recon_u, recon_v,
    output logic decoded_fire, scaled_fire,
    output logic [23:0] decoded_addr,
    output logic [8*PLANAR_BYTES-1:0] decoded_pixels,
    output logic [2*PLANAR_BYTES-1:0] scaled_pixel,
    input logic [8*PLANAR_BYTES-1:0] external_ref_sample,
    input logic external_ref_valid, external_write_ready,
    output logic external_ref_ready, external_write_valid,
    output logic [23:0] external_ref_addr
);
    localparam logic [23:0] U_START = 24'd8294400;
    localparam logic [23:0] V_START = 24'd10368000;
    typedef enum logic [1:0] {RUN, COMPLETE, NEED_RESET} state_t;
    state_t state;
    logic dec_s_ready, dec_pixel, dec_done, dec_closed;
    logic [7:0] dec_status;
    logic scaled_closed, dec_pixel_ready, scaler_in_ready, encoder_ready;
    logic encoder_valid, encoder_last, encoder_error, encoder_closed;
    logic saw_pixel, nonuniform, fatal;
    logic [1:0] component;
    logic plane_start;
    logic [7:0] reference_value [3], candidate_value [3];
    logic scaler_valid, scaler_last, scaler_ready, scale_push, scaled_last;
    logic [2*PLANAR_BYTES-1:0] scaler_pixel;
    logic [2*PLANAR_BYTES:0] scaled_queue [2];
    logic scaled_read, scaled_write;
    logic [1:0] scaled_count;
    logic dec_inter, ref_required, have_reference, surface_ready, pixel_offer;

    assign s_ready = !rst && state == RUN && !dec_closed && dec_s_ready;
    assign component = decoded_addr < U_START ? 0 : decoded_addr < V_START ? 1 : 2;
    assign plane_start = decoded_addr == 0 || decoded_addr == U_START || decoded_addr == V_START;
    assign ref_required = SPATIAL_CTU && dec_inter;
    assign have_reference = !ref_required || external_ref_valid;
    assign surface_ready = !SPATIAL_CTU || external_write_ready;
    assign pixel_offer = !rst && state == RUN && dec_pixel;
    assign dec_pixel_ready = have_reference && surface_ready && scaler_in_ready;
    assign external_ref_ready = pixel_offer && ref_required && surface_ready && scaler_in_ready;
    assign external_write_valid = pixel_offer && SPATIAL_CTU && have_reference && scaler_in_ready;
    assign decoded_fire = !rst && state == RUN && dec_pixel && dec_pixel_ready;
    assign scaler_ready = state == RUN && scaled_count != 2;
    assign scale_push = scaler_valid && scaler_ready;
    assign scaled_fire = !rst && state == RUN && scaled_count != 0 && encoder_ready;
    assign {scaled_last, scaled_pixel} = scaled_queue[scaled_read];
    assign byte_valid = !rst && state == RUN && !nonuniform && encoder_valid;
    assign byte_last = byte_valid && encoder_last;
    assign done_valid = !rst && state == COMPLETE;

    hevc_annexb_ctu #(.UHD_PROFILE(1), .PIXELS_PER_BEAT(PLANAR_BYTES), .SPATIAL_CTU(SPATIAL_CTU),
                     .INTEGER_MOTION(INTEGER_MOTION)) decoder (
        .clk(clk), .rst(rst), .s_valid(s_valid && state == RUN && !dec_closed),
        .s_last(s_last), .s_data(s_data), .s_ready(dec_s_ready),
        .ref_addr(external_ref_addr), .ref_sample(SPATIAL_CTU ? external_ref_sample : {PLANAR_BYTES{reference_value[component]}}),
        .pixel_valid(dec_pixel),
        .pixel_ready(state == RUN && dec_pixel_ready), .pixel_addr(decoded_addr),
        .pixel_sample(decoded_pixels), .done_valid(dec_done),
        .done_ready(state == RUN && !dec_closed), .status(dec_status),
        .slice_qp(), .slice_poc(), .slice_inter(dec_inter), .cabac_bits_used(), .cabac_bytes_received()
    );
    planar_box2_packed #(.INPUT_BYTES(PLANAR_BYTES)) scaler (
        .clk(clk), .rst(rst), .in_valid(pixel_offer && have_reference && surface_ready),
        .in_ready(scaler_in_ready), .in_pixel(decoded_pixels), .out_valid(scaler_valid),
        .out_ready(scaler_ready), .out_pixel(scaler_pixel), .out_last(scaler_last)
    );
    av1_dc_gop1080 #(.ENABLE_BOTTOM_LUMA_AC(ENABLE_BOTTOM_LUMA_AC), .INPUT_BYTES(PLANAR_BYTES/4)) encoder (
        .clk(clk), .rst(rst), .pixel_valid(state == RUN && scaled_count != 0),
        .pixel_ready(encoder_ready), .pixel(scaled_pixel), .byte_valid(encoder_valid),
        .byte_ready(state == RUN && !nonuniform && byte_ready), .byte_data(byte_data),
        .byte_last(encoder_last), .error(encoder_error),
        .recon_sb(recon_sb), .recon_y(recon_y), .recon_u(recon_u), .recon_v(recon_v)
    );

    // Elastic register boundary between the scaler RAM and encoder counters.
    // The second slot keeps both handshakes independent at one packed beat per clock.
    always_ff @(posedge clk) begin
        if (scale_push) scaled_queue[scaled_write] <= {scaler_last, scaler_pixel};
        if (rst) begin
            scaled_read <= 0;
            scaled_write <= 0;
            scaled_count <= 0;
        end else begin
            if (scale_push) scaled_write <= !scaled_write;
            if (scaled_fire) scaled_read <= !scaled_read;
            case ({scale_push, scaled_fire})
                2'b10: scaled_count <= scaled_count + 1'b1;
                2'b01: scaled_count <= scaled_count - 1'b1;
                default: ;
            endcase
        end
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= RUN;
            status <= 0;
            dec_closed <= 0;
            scaled_closed <= 0;
            encoder_closed <= 0;
            saw_pixel <= 0;
            nonuniform <= 0;
            fatal <= 0;
            for (int i=0; i<3; i++) reference_value[i] <= 0;
        end else case (state)
            RUN: begin
                if (decoded_fire) begin
                    saw_pixel <= 1;
                    if (!SPATIAL_CTU) begin
                        if (plane_start) candidate_value[component] <= decoded_pixels[7:0];
                        if (decoded_pixels != {PLANAR_BYTES{plane_start ? decoded_pixels[7:0]
                                                            : candidate_value[component]}})
                            nonuniform <= 1;
                    end
                end
                if (scaled_fire && scaled_last) scaled_closed <= 1;
                if (byte_last && byte_ready) encoder_closed <= 1;
                if (dec_done && !dec_closed) begin
                    dec_closed <= 1;
                    status <= dec_status;
                    if (dec_status == 0 && !nonuniform)
                        for (int i=0; i<3; i++) reference_value[i] <= candidate_value[i];
                    if (dec_status != 0) begin
                        fatal <= saw_pixel;
                        state <= COMPLETE;
                    end
                end
                if (encoder_error || nonuniform || (encoder_closed && !scaled_closed)) begin
                    status <= 8'hf1;
                    fatal <= 1;
                    state <= COMPLETE;
                end else if (dec_closed && scaled_closed && encoder_closed) state <= COMPLETE;
            end
            COMPLETE: if (done_ready) begin
                state <= fatal ? NEED_RESET : RUN;
                dec_closed <= 0;
                scaled_closed <= 0;
                encoder_closed <= 0;
                saw_pixel <= 0;
                nonuniform <= 0;
            end
            NEED_RESET: ;
            default: state <= NEED_RESET;
        endcase
    end
endmodule
