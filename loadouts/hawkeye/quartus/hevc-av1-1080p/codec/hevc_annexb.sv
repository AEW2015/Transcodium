// One AU per s_last. Tokens: 0 NAL header (data = temporal_id_plus1),
// 1 RBSP payload byte, 2 AU completion (data = error bit mask).
// Malformed AUs can produce diagnostic tokens but must never commit a surface.
module hevc_annexb (
    input logic clk, rst,
    input logic s_valid, s_last,
    input logic [7:0] s_data,
    output logic s_ready,
    output logic m_valid,
    input logic m_ready,
    output logic [1:0] m_kind,
    output logic [5:0] m_nal,
    output logic [7:0] m_data
);
    typedef enum logic [2:0] {GET, SCAN, ZEROS, DATA, FINALIZE, COMPLETE} state_t;
    typedef enum logic [1:0] {SEEK, H0, H1, PAYLOAD} phase_t;
    state_t state;
    phase_t phase;
    logic [7:0] byte_in, first_header, errors;
    logic last_in, check_escape, drop_byte, emitted;
    logic [1:0] zeros;
    logic extra_zero;
    assign s_ready = state == GET && !rst;

    always_comb begin
        m_valid = 1'b0;
        m_kind = 1;
        m_data = byte_in;
        if (state == SCAN && phase == H1) begin
            m_valid = 1'b1;
            m_kind = 0;
            m_data = {5'b0, byte_in[2:0]};
        end else if (state == ZEROS) begin
            m_valid = 1'b1;
            m_data = 0;
        end else if (state == DATA) begin
            m_valid = !drop_byte;
        end else if (state == COMPLETE) begin
            m_valid = 1'b1;
            m_kind = 2;
            m_data = errors;
        end
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= GET;
            phase <= SEEK;
            errors <= 0;
            zeros <= 0;
            extra_zero <= 0;
            check_escape <= 0;
            emitted <= 0;
            m_nal <= 0;
        end else begin
            case (state)
                GET: if (s_valid) begin
                    byte_in <= s_data;
                    last_in <= s_last;
                    state <= SCAN;
                end
                SCAN: begin
                    case (phase)
                        H0: begin
                            first_header <= byte_in;
                            m_nal <= byte_in[6:1];
                            phase <= H1;
                            state <= last_in ? FINALIZE : GET;
                        end
                        H1: if (m_ready) begin
                            if (first_header[7] || first_header[0] ||
                                byte_in[7:3] != 0 || byte_in[2:0] == 0)
                                errors[1] <= 1'b1;
                            phase <= PAYLOAD;
                            emitted <= 0;
                            state <= last_in ? FINALIZE : GET;
                        end
                        default: begin
                            if (check_escape && byte_in > 3)
                                errors[2] <= 1'b1;
                            check_escape <= 0;
                            if (byte_in == 0) begin
                                if (zeros < 2) zeros <= zeros + 1'b1;
                                else extra_zero <= 1'b1;
                                state <= last_in ? FINALIZE : GET;
                            end else if (zeros == 2 && byte_in == 1) begin
                                if (phase == PAYLOAD && !emitted) errors[3] <= 1'b1;
                                zeros <= 0;
                                extra_zero <= 0;
                                phase <= H0;
                                state <= last_in ? FINALIZE : GET;
                            end else if (phase == SEEK) begin
                                errors[0] <= 1'b1;
                                zeros <= 0;
                                extra_zero <= 0;
                                state <= last_in ? FINALIZE : GET;
                            end else begin
                                if (extra_zero || (zeros == 2 && byte_in == 2))
                                    errors[2] <= 1'b1;
                                extra_zero <= 0;
                                drop_byte <= zeros == 2 && byte_in == 3;
                                check_escape <= zeros == 2 && byte_in == 3;
                                state <= zeros == 0 ? DATA : ZEROS;
                            end
                        end
                    endcase
                end
                ZEROS: if (m_ready) begin
                    emitted <= 1;
                    zeros <= zeros - 1'b1;
                    if (zeros == 1) state <= DATA;
                end
                DATA: if (drop_byte || m_ready) begin
                    if (!drop_byte) emitted <= 1;
                    state <= last_in ? FINALIZE : GET;
                end
                FINALIZE: begin
                    if (phase != PAYLOAD || !emitted) errors[3] <= 1'b1;
                    // A VCL NAL can end in 00 00 03 after a cabac_zero_word.
                    if (check_escape && m_nal >= 32) errors[2] <= 1'b1;
                    state <= COMPLETE;
                end
                COMPLETE: if (m_ready) begin
                    state <= GET;
                    phase <= SEEK;
                    zeros <= 0;
                    extra_zero <= 0;
                    emitted <= 0;
                    check_escape <= 0;
                    errors <= 0;
                end
                default: state <= GET;
            endcase
        end
    end
endmodule
