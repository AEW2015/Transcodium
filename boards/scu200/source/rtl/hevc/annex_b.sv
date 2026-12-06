`timescale 1ns/1ps
// Annex B access units enter as bytes. The sink receives RBSP payload bytes
// with NAL metadata and boundary flags. nal_type excludes the two header bytes.
module hevc_annex_b (
    input  logic clk, reset,
    input  logic in_valid,
    output logic in_ready,
    input  logic [7:0] in_data,
    input  logic in_last,
    output logic out_valid,
    input  logic out_ready,
    output logic [7:0] out_data,
    output logic [5:0] out_nal_type,
    output logic out_first, out_last, out_au_last,
    output logic malformed
);
    typedef enum logic [2:0] {SEARCH, HEADER_HI, HEADER_LO, PAYLOAD, ZEROS, HOLD_BYTE, NAL_END} state_t;
    state_t state, after_end;
    logic [1:0] zero_count;
    logic [5:0] nal_type;
    logic [7:0] pending_byte, held_byte;
    logic pending_valid, pending_first, escaped, held_last, unit_last;
    logic release_byte, release_last;

    always_comb begin
        in_ready = state == SEARCH || state == HEADER_HI || state == HEADER_LO || state == PAYLOAD;
        release_byte = 0;
        release_last = 0;
        if (state == ZEROS || (state == HOLD_BYTE && (held_byte != 0 || held_last)))
            release_byte = pending_valid;
        if (state == NAL_END) begin
            release_byte = pending_valid;
            release_last = 1;
        end
        out_valid = release_byte && !reset;
        out_data = pending_byte;
        out_nal_type = nal_type;
        out_first = pending_first;
        out_last = release_last;
        out_au_last = release_last && unit_last;
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= SEARCH;
            zero_count <= 0;
            pending_valid <= 0;
            pending_first <= 0;
            malformed <= 0;
            escaped <= 0;
        end else begin
            case (state)
                SEARCH: if (in_valid) begin
                    if (in_data == 0 && !in_last) begin
                        if (zero_count < 3) zero_count <= zero_count + 1'b1;
                    end else begin
                        if (in_data == 1 && zero_count >= 2 && !in_last)
                            state <= HEADER_HI;
                        else
                            malformed <= 1;
                        zero_count <= 0;
                    end
                end
                HEADER_HI: if (in_valid) begin
                    if (in_last || in_data[7] || in_data[0]) begin
                        malformed <= 1;
                        state <= SEARCH;
                    end else begin
                        nal_type <= in_data[6:1];
                        state <= HEADER_LO;
                    end
                end
                HEADER_LO: if (in_valid) begin
                    if (in_last || in_data[7:3] != 0 || in_data[2:0] == 0) begin
                        malformed <= 1;
                        state <= SEARCH;
                    end else begin
                        escaped <= 0;
                        pending_valid <= 0;
                        state <= PAYLOAD;
                    end
                end
                PAYLOAD: if (in_valid) begin
                    if (!escaped && in_data == 0) begin
                        if (zero_count < 3) zero_count <= zero_count + 1'b1;
                        if (in_last) begin
                            after_end <= SEARCH;
                            unit_last <= 1;
                            state <= NAL_END;
                        end
                    end else if (!escaped && in_data == 1 && zero_count >= 2) begin
                        after_end <= in_last ? SEARCH : HEADER_HI;
                        unit_last <= in_last;
                        malformed <= malformed || in_last;
                        state <= NAL_END;
                    end else if (!escaped && zero_count == 2 && in_data == 3 && !in_last) begin
                        // Flush the two zeros already in the RBSP before processing
                        // the escaped byte, which may itself be a zero.
                        escaped <= 1;
                        state <= ZEROS;
                        held_last <= 0;
                    end else begin
                        if ((escaped && in_data > 3) || (!escaped && zero_count == 3))
                            malformed <= 1;
                        escaped <= 0;
                        held_byte <= in_data;
                        held_last <= in_last;
                        state <= zero_count == 0 ? HOLD_BYTE : ZEROS;
                    end
                end
                ZEROS: if (!pending_valid || out_ready) begin
                    pending_first <= !pending_valid;
                    pending_valid <= 1;
                    pending_byte <= 0;
                    zero_count <= zero_count - 1'b1;
                    if (zero_count == 1) state <= escaped ? PAYLOAD : HOLD_BYTE;
                end
                HOLD_BYTE: begin
                    if (held_byte == 0 && !held_last) begin
                        // This zero arrived after an emulation-prevention byte.
                        // Delay it so a following EBSP zero-run is recognized.
                        zero_count <= 1;
                        state <= PAYLOAD;
                    end else if (!pending_valid || out_ready) begin
                        pending_first <= !pending_valid;
                        pending_valid <= 1;
                        pending_byte <= held_byte;
                        state <= PAYLOAD;
                        if (held_last) begin
                            after_end <= SEARCH;
                            unit_last <= 1;
                            state <= NAL_END;
                        end
                    end
                end
                NAL_END: if (!pending_valid || out_ready) begin
                    malformed <= malformed || !pending_valid;
                    pending_valid <= 0;
                    zero_count <= 0;
                    state <= after_end;
                end
                default: state <= SEARCH;
            endcase
        end
    end
endmodule
