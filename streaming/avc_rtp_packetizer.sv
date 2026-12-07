// RFC 6184 packetization mode 1. One input NAL unit without an Annex B start code.
module avc_rtp_packetizer #(
    parameter int MAX_PAYLOAD = 1100
) (
    input  logic        clk, rst,
    input  logic        nal_valid,
    output logic        nal_ready, nal_error,
    input  logic [23:0] nal_bytes,
    input  logic        end_of_access_unit,
    input  logic [31:0] timestamp, ssrc,
    input  logic [15:0] initial_sequence,
    output logic [15:0] next_sequence,
    input  logic [6:0]  payload_type,
    input  logic        input_valid,
    output logic        input_ready,
    input  logic [7:0]  input_data,
    output logic        output_valid,
    input  logic        output_ready,
    output logic [7:0]  output_data,
    output logic        output_first, output_last
);
    localparam logic [23:0] BODY_CAPACITY = 24'(MAX_PAYLOAD - 2);
    typedef enum logic [2:0] {IDLE, READ_HEADER, DESCRIPTOR, PREFIX1, PREFIX2, BODY} state_t;
    state_t state;
    logic [23:0] remaining;
    logic [15:0] chunk_bytes, body_left, payload_bytes;
    logic [31:0] stamp, source;
    logic [6:0]  payload_kind;
    logic [7:0]  nal_header, framed_data;
    logic        fragment, first_fragment, terminal, marker_at_end;
    logic        packet_ready, framed_valid, framed_ready;

    initial begin
        if (MAX_PAYLOAD < 3 || MAX_PAYLOAD > 65535)
            $error("AVC RTP payload size must be between 3 and 65535 bytes");
    end

    assign nal_ready = !rst && state == IDLE;
    assign input_ready = !rst && (state == READ_HEADER || (state == BODY && framed_ready));
    assign terminal = !fragment || remaining <= BODY_CAPACITY;
    assign chunk_bytes = terminal ? 16'(remaining) : 16'(BODY_CAPACITY);
    assign payload_bytes = chunk_bytes + (fragment ? 16'd2 : 16'd1);
    assign framed_valid = state == PREFIX1 || state == PREFIX2 || (state == BODY && input_valid);
    assign framed_data = state == PREFIX1 ? (fragment ? {nal_header[7:5], 5'd28} : nal_header) :
                         state == PREFIX2 ? {first_fragment, terminal, 1'b0, nal_header[4:0]} : input_data;

    stream_framer #(.FIXED_MODE(0)) rtp (
        .clk, .rst, .request_valid(state == DESCRIPTOR), .request_ready(packet_ready),
        .mode(4'd0), .size(payload_bytes), .sequence_number(next_sequence),
        .timestamp(stamp), .stream_id(source), .extra(32'b0), .row(16'b0), .offset(16'b0),
        .payload_type(payload_kind), .marker(marker_at_end && terminal), .frame_id(1'b0),
        .rejected(), .input_valid(framed_valid), .input_ready(framed_ready), .input_data(framed_data),
        .output_valid, .output_ready, .output_data, .output_first, .output_last
    );

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
            next_sequence <= 0;
            nal_error <= 0;
        end else begin
            nal_error <= 0;
            case (state)
                IDLE: if (nal_valid) begin
                    if (nal_bytes == 0) nal_error <= 1;
                    else begin
                        remaining <= nal_bytes - 1'b1;
                        next_sequence <= initial_sequence;
                        fragment <= nal_bytes > 24'(MAX_PAYLOAD);
                        first_fragment <= 1;
                        marker_at_end <= end_of_access_unit;
                        stamp <= timestamp;
                        source <= ssrc;
                        payload_kind <= payload_type;
                        state <= READ_HEADER;
                    end
                end
                READ_HEADER: if (input_valid) begin
                    nal_header <= input_data;
                    if (input_data[7] || input_data[4:0] == 0 || input_data[4:0] > 23) begin
                        nal_error <= 1;
                        state <= IDLE;
                    end else state <= DESCRIPTOR;
                end
                DESCRIPTOR: if (packet_ready) begin
                    next_sequence <= next_sequence + 1'b1;
                    body_left <= chunk_bytes;
                    state <= PREFIX1;
                end
                PREFIX1: if (framed_ready) begin
                    if (fragment) state <= PREFIX2;
                    else state <= body_left == 0 ? IDLE : BODY;
                end
                PREFIX2: if (framed_ready) state <= BODY;
                BODY: if (framed_ready && input_valid) begin
                    remaining <= remaining - 1'b1;
                    body_left <= body_left - 1'b1;
                    if (body_left == 1) begin
                        first_fragment <= 0;
                        state <= remaining == 1 ? IDLE : DESCRIPTOR;
                    end
                end
                default: state <= IDLE;
            endcase
        end
    end
endmodule
