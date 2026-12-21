// One autonomous fixed-profile Annex B access unit per s_last. Parameter sets
// are admitted against their entire audited RBSP, including trailing bits.
// Slice fields and CABAC payload are parsed per picture in hardware. A new
// canonical VPS/SPS/PPS may be sent at any IDR; unsupported variants reject.
module hevc_annexb_ctu #(
    parameter bit TWO_CTU_ROWS=0, // 0: 32x32, 1: 128x64, both CTU32
    parameter bit UHD_PROFILE=0,
    parameter int PIXELS_PER_BEAT=1, // 1, 4, or 8; lowest address in bits 7:0
    parameter bit SPATIAL_CTU=0, // CTU32 color map on the minCU32 intra profile
    parameter bit INTEGER_MOTION=0,
    parameter bit VERTICAL_MOTION=0, // opt-in two-dimensional integer motion
    parameter bit MIN_CU8_PROBE=0, // parse the first camera IDR intra CU without publishing pixels
    localparam int WIDTH=UHD_PROFILE ? 3840 : (TWO_CTU_ROWS ? 128 : 32),
    localparam int HEIGHT=UHD_PROFILE ? 2160 : (TWO_CTU_ROWS ? 64 : 32)
) (
    input logic clk, rst,
    input logic s_valid, s_last,
    input logic [7:0] s_data,
    output logic s_ready,
    input logic [8*PIXELS_PER_BEAT-1:0] ref_sample,
    output logic [$clog2(WIDTH*HEIGHT*3/2)-1:0] ref_addr,
    output logic pixel_valid,
    input logic pixel_ready,
    output logic [$clog2(WIDTH*HEIGHT*3/2)-1:0] pixel_addr,
    output logic [8*PIXELS_PER_BEAT-1:0] pixel_sample,
    output logic done_valid,
    input logic done_ready,
    output logic [7:0] status,
    output logic [5:0] slice_qp,
    output logic [7:0] slice_poc,
    output logic slice_inter,
    output logic [31:0] cabac_bits_used, cabac_bytes_received
);
    typedef enum logic [2:0] {PARSE, START_CORE, LAST_BYTE, WAIT_CORE, RETIRE} state_t;
    state_t state;
    logic input_closed, framer_ready, token_valid, token_ready;
    logic [1:0] kind;
    logic [5:0] nal, active_nal;
    logic [7:0] data;
    assign s_ready=framer_ready && !input_closed;
    hevc_annexb frontend(.clk,.rst,.s_valid(s_valid && !input_closed),.s_last,.s_data,
        .s_ready(framer_ready),.m_valid(token_valid),.m_ready(token_ready),.m_kind(kind),.m_nal(nal),.m_data(data));

    // Only static session metadata is matched. VCL headers and residuals never
    // enter the pattern table. Changing timing VUI or parameter IDs requires a
    // new checked profile or a semantic hardware VPS/SPS/PPS reader.
    localparam logic [151:0] VPS=UHD_PROFILE ? 152'h0c01ffff016000000090000000000096ba0240 :
                152'h0c01ffff01600000009000000000001eba0240;
    localparam logic [255:0] SPS=TWO_CTU_ROWS ?
                256'h0101600000009000000000001ea010204165ba793099a02000000020000003c1 :
                256'h0101600000009000000000001ea04208596e9e4c26680800000008000000f040;
    // CTU32/minCU32 codes 3840x2176 with a 16-line bottom crop. CTU32/minCU16
    // codes 3840x2160 directly and infers the split in each bottom-row CTU.
    localparam logic [287:0] UHD_PAD_SPS=288'h01016000000090000000000096a001e02002207c4e5ba793099a02000000020000003c10;
    localparam logic [279:0] UHD_EDGE_SPS=280'h01016000000090000000000096a001e020021c596e9293099a02000000020000003c10;
    localparam logic [279:0] UHD_CAMERA_SPS=280'h01016000000090000000000096a001e020021c596eae4c2e680800000008000000f040;
    localparam logic [39:0] PPS=40'hc17181a480;
    logic [2:0] profile_ok;
    logic [5:0] param_count, param_length;
    logic param_active, param_match, edge_match, camera_match, active_min_cu_16, active_min_cu_8;
    logic [7:0] edge_expected, camera_expected;
    assign edge_expected=param_count<35 ? UHD_EDGE_SPS[279-8*int'(param_count) -: 8] : 0;
    assign camera_expected=param_count<35 ? UHD_CAMERA_SPS[279-8*int'(param_count) -: 8] : 0;
    logic [7:0] param_expected;
    always_comb begin
        param_expected=0;
        case(active_nal)
            32: begin
                param_length=19;
                if(param_count<19) param_expected=VPS[151-(8*int'(param_count)) -: 8];
            end
            33: begin
                param_length=UHD_PROFILE ? 36 : 32;
                if(UHD_PROFILE) begin
                    if(param_count<36) param_expected=UHD_PAD_SPS[287-(8*int'(param_count)) -: 8];
                end else if(param_count<32) param_expected=SPS[255-(8*int'(param_count)) -: 8];
            end
            default: begin
                param_length=5;
                if(param_count<5) param_expected=PPS[39-(8*int'(param_count)) -: 8];
            end
        endcase
    end
    logic reading_header, found_vcl, core_active, ref_valid, nal_is_reference, have_held;
    logic [7:0] held_byte, last_poc;
    logic header_ready, header_done, header_start, header_cancel, hdr_inter, hdr_multi, latched_multi, hdr_merge_suffix, latched_merge_suffix;
    logic [5:0] hdr_qp;
    logic [7:0] hdr_poc;
    logic [3:0] hdr_error;
    logic supported_vcl;
    assign supported_vcl=nal inside {0,1,19,20};
    assign header_start=state==PARSE && token_valid && token_ready && kind==0 && supported_vcl &&
                        !found_vcl && status==0 && data==1;
    assign header_cancel=state==PARSE && token_valid && token_ready && kind!=1 && reading_header;
    hevc_slice_header_reader headers(.clk,.rst,.start(header_start),.cancel(header_cancel),.nal_type(nal),
        .s_valid(token_valid && kind==1 && reading_header && state==PARSE),.s_data(data),.s_ready(header_ready),
        .done(header_done),.error(hdr_error),.inter(hdr_inter),.multi_merge(hdr_multi),.merge_suffix(hdr_merge_suffix),.qp(hdr_qp),.poc(hdr_poc));

    logic core_ready, byte_ready, core_pixel, core_done, use_body;
    logic [3:0] core_status;
    logic [31:0] bits_used, bytes_received;
    assign use_body=state==PARSE && active_nal<32 && core_active && !reading_header && status==0;
    always_comb begin
        token_ready=0;
        if(state==PARSE) begin
            if(reading_header) token_ready=header_ready && !header_done;
            else if(kind==1 && use_body) token_ready=!have_held || byte_ready;
            else token_ready=1;
        end
    end
    hevc_cabac_ctu_stream #(.WIDTH(WIDTH),.HEIGHT(HEIGHT),.PIXELS_PER_BEAT(PIXELS_PER_BEAT),
        .SPATIAL_CTU(SPATIAL_CTU),.INTEGER_MOTION(INTEGER_MOTION),.VERTICAL_MOTION(VERTICAL_MOTION),.MIN_CU8_PROBE(MIN_CU8_PROBE))
        decoder(.clk,.rst,.job_valid(state==START_CORE),.job_ready(core_ready),
        .job_inter(slice_inter),.job_min_cu_16(active_min_cu_16),.job_min_cu_8(active_min_cu_8),
        .job_has_ref(ref_valid),.job_multi_merge(latched_multi),.job_merge_suffix(latched_merge_suffix),.job_qp(slice_qp),
        .s_valid(state==LAST_BYTE || (use_body && have_held && token_valid && kind==1)),
        .s_last(state==LAST_BYTE),.s_data(held_byte),.s_valid_bits(have_held ? 4'd8 : 4'd0),.s_ready(byte_ready),
        .ref_sample,.ref_addr,.pixel_valid(core_pixel),.pixel_ready(status==0 ? pixel_ready : 1'b1),
        .pixel_addr,.pixel_sample,.done_valid(core_done),.done_ready(state==WAIT_CORE),
        .status(core_status),.bin_count(),.bits_used,.bytes_received);
    assign pixel_valid=state==WAIT_CORE && status==0 && core_pixel;
    assign done_valid=state==RETIRE;

    always_ff @(posedge clk) begin
        if(rst) begin
            active_min_cu_16<=0;active_min_cu_8<=0;state<=PARSE; input_closed<=0;status<=0;profile_ok<=0;ref_valid<=0;last_poc<=0;
            active_nal<=63;param_active<=0;found_vcl<=0;reading_header<=0;core_active<=0;have_held<=0;
            slice_qp<=0;slice_poc<=0;slice_inter<=0;cabac_bits_used<=0;cabac_bytes_received<=0;
        end else begin
            if(s_valid && s_ready && s_last) input_closed<=1;
            case(state)
                PARSE: begin
                    if(reading_header && header_done) begin
                        reading_header<=0;
                        slice_inter<=hdr_inter;slice_qp<=hdr_qp;slice_poc<=hdr_poc;latched_multi<=hdr_multi;latched_merge_suffix<=hdr_merge_suffix;
                        if(hdr_error!=0) status<={4'h3,hdr_error};
                        else if(profile_ok!=7) status<=8'h20;
                        else if(MIN_CU8_PROBE && active_min_cu_8 && hdr_inter) status<=8'h20;
                        else if(hdr_inter && (!ref_valid || hdr_poc!=last_poc+8'd1)) status<=8'h41;
                        else state<=START_CORE;
                    end else if(token_valid && token_ready) begin
                        if(kind!=1) begin
                            if(param_active) begin
                                if(UHD_PROFILE && active_nal==33 && edge_match && param_count==35) begin
                                    profile_ok[1]<=1;
                                    active_min_cu_16<=1;
                                    active_min_cu_8<=0;
                                end else if(MIN_CU8_PROBE && UHD_PROFILE && active_nal==33 && camera_match && param_count==35) begin
                                    profile_ok[1]<=1;
                                    active_min_cu_16<=0;
                                    active_min_cu_8<=1;
                                end else if(param_match && param_count==param_length) begin
                                    profile_ok[active_nal[1:0]]<=1;
                                    if(active_nal==33) begin
                                        active_min_cu_16<=0;
                                        active_min_cu_8<=0;
                                    end
                                end
                                else begin profile_ok[active_nal[1:0]]<=0;status<=8'h20;end
                            end
                            param_active<=0;
                            if(reading_header) begin status<=8'h38;reading_header<=0;end
                        end
                        case(kind)
                            0: begin
                                active_nal<=nal;
                                if(nal>=32 && nal<=34) begin
                                    param_active<=1;param_match<=data==1;edge_match<=data==1;
                                    camera_match<=MIN_CU8_PROBE && data==1;param_count<=0;
                                    if(found_vcl) status<=8'h22;
                                end else if(nal<32) begin
                                    if(!supported_vcl || data!=1) status<=8'h21;
                                    else if(found_vcl) status<=8'h22;
                                    found_vcl<=1;
                                    nal_is_reference<=nal!=0;
                                    if(header_start) reading_header<=1;
                                end else if(!(nal inside {35,36,37,38,39,40})) status<=8'h21;
                            end
                            1: if(param_active) begin
                                if(param_count>=35 || data!=edge_expected) edge_match<=0;
                                if(param_count>=35 || data!=camera_expected) camera_match<=0;
                                if(param_count>=param_length || data!=param_expected) param_match<=0;
                                if(param_count!=63) param_count<=param_count+1'b1;
                            end else if(use_body) begin held_byte<=data;have_held<=1;end
                            2: begin
                                if(data!=0) status<={4'h1,data[3:0]};
                                else if(!found_vcl) status<=8'h23;
                                if(core_active) state<=LAST_BYTE;
                                else state<=RETIRE;
                            end
                            default: status<=8'h21;
                        endcase
                    end
                end
                START_CORE: if(core_ready) begin core_active<=1;state<=PARSE;end
                LAST_BYTE: if(byte_ready) state<=WAIT_CORE;
                WAIT_CORE: if(core_done) begin
                    cabac_bits_used<=bits_used;cabac_bytes_received<=bytes_received;
                    if(status==0) begin
                        if(core_status==0) begin ref_valid<=nal_is_reference;last_poc<=slice_poc;end
                        else status<={4'h5,core_status};
                    end
                    state<=RETIRE;
                end
                RETIRE: if(done_ready) begin
                    status<=0;found_vcl<=0;core_active<=0;have_held<=0;reading_header<=0;
                    input_closed<=0;active_nal<=63;cabac_bits_used<=0;cabac_bytes_received<=0;
                    state<=PARSE;
                end
                default: state<=PARSE;
            endcase
        end
    end
endmodule
