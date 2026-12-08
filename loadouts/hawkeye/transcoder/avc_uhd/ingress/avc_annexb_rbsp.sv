// Annex B byte-stream framing. Each input packet is one access unit.
// A payload token holds up to three unescaped bytes, oldest in bits 7:0.
module avc_annexb_rbsp (
    input  logic        clk, reset,
    input  logic        byte_valid, byte_last,
    output logic        byte_ready,
    input  logic [7:0]  byte_data,
    output logic        token_valid,
    input  logic        token_ready,
    output logic        nal_start, nal_end, au_end, framing_error,
    output logic [7:0]  nal_header,
    output logic [1:0]  rbsp_count,
    output logic [23:0] rbsp_data
);
    typedef enum logic [1:0] {SEARCH, HEADER, PAYLOAD} state_t;
    state_t state;
    logic [1:0] zeros;
    logic escaped;
    logic start_code, escape_byte, bad_escape, bad_payload, bad_header;

    assign byte_ready = !reset && (!token_valid || token_ready);
    assign start_code = zeros >= 2 && byte_data == 1;
    assign escape_byte = !escaped && zeros == 2 && byte_data == 3;
    assign bad_escape = escaped && byte_data > 3;
    assign bad_payload = bad_escape || (zeros == 2 && byte_data == 2) ||
                         (zeros == 3 && !start_code && byte_data != 0);
    assign bad_header = byte_data[7] || byte_data[4:0] == 0;

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= SEARCH;
            zeros <= 0;
            escaped <= 0;
            token_valid <= 0;
            nal_start <= 0;
            nal_end <= 0;
            au_end <= 0;
            framing_error <= 0;
            nal_header <= 0;
            rbsp_count <= 0;
            rbsp_data <= 0;
        end else if (byte_ready) begin
            token_valid <= 0;
            if (byte_valid) begin
                nal_start <= 0;
                nal_end <= 0;
                au_end <= byte_last;
                framing_error <= 0;
                rbsp_count <= 0;
                rbsp_data <= 0;
                case (state)
                    SEARCH: begin
                        if (start_code) begin
                            state <= HEADER;
                            zeros <= 0;
                        end else if (byte_data == 0) begin
                            if (zeros != 3) zeros <= zeros + 1'b1;
                        end else begin
                            token_valid <= 1;
                            framing_error <= 1;
                            zeros <= 0;
                        end
                        if (byte_last) begin
                            token_valid <= 1;
                            framing_error <= 1;
                        end
                    end
                    HEADER: begin
                        token_valid <= 1;
                        framing_error <= bad_header || byte_last;
                        if (bad_header) begin
                            state <= SEARCH;
                            zeros <= {1'b0, byte_data == 0};
                        end else begin
                            nal_header <= byte_data;
                            nal_start <= 1;
                            nal_end <= byte_last;
                            state <= PAYLOAD;
                            zeros <= 0;
                        end
                    end
                    PAYLOAD: begin
                        escaped <= 0;
                        if (start_code) begin
                            token_valid <= 1;
                            nal_end <= 1;
                            framing_error <= byte_last;
                            state <= HEADER;
                            zeros <= 0;
                        end else if (byte_data == 0) begin
                            if (zeros != 3) zeros <= zeros + 1'b1;
                        end else begin
                            token_valid <= 1;
                            framing_error <= bad_payload || (escape_byte && byte_last);
                            case (zeros)
                                0: begin rbsp_count <= 1; rbsp_data[7:0] <= byte_data; end
                                1: begin rbsp_count <= 2; rbsp_data[15:8] <= byte_data; end
                                2: begin
                                    if (escape_byte) begin
                                        rbsp_count <= 2;
                                        escaped <= 1;
                                    end else begin
                                        rbsp_count <= 3;
                                        rbsp_data[23:16] <= byte_data;
                                    end
                                end
                                default: ;
                            endcase
                            zeros <= 0;
                        end
                        if (byte_last) begin
                            token_valid <= 1;
                            nal_end <= 1;
                        end
                    end
                    default: state <= SEARCH;
                endcase
                // Terminal zero bytes belong to Annex B trailing_zero_8bits.
                if (byte_last) begin
                    state <= SEARCH;
                    zeros <= 0;
                    escaped <= 0;
                end
            end
        end
    end
endmodule
