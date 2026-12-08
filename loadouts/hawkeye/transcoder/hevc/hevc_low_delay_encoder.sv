// Main HEVC with one short-term reference. IDR and changed P units use PCM;
// unchanged P units use skip with merge candidate zero and no temporal MVP.
// Source and reconstruction match. The caller rotates distinct DMA-fenced
// current/reference surfaces after accepting the encoded access unit.
module hevc_low_delay_encoder #(
    parameter int HEADER_BYTES = 1,
    parameter string HEADER_FILE = "header.hex",
    parameter string PREFIX_FILE = "prefixes.hex"
) (
    input  logic       clk, reset,
    input  logic       start_valid,
    output logic       start_ready,
    input  logic       force_idr,
    output logic       reference_required,
    input  logic       sample_valid,
    output logic       sample_ready,
    input  logic [7:0] sample_data, reference_data,
    output logic       byte_valid,
    input  logic       byte_ready,
    output logic [7:0] byte_data,
    output logic       byte_last,
    input  logic       publish_valid,
    output logic       publish_ready,
    input  logic       publish_success
);
    typedef enum logic [3:0] {
        IDLE, IDR, HEADER, LOAD, SKIP_FLAG, PRED_MODE, PART, PCM_FLAG,
        FLUSH_PCM, WAIT_PCM, PCM, CTU_END, FLUSH_END, WAIT_END, PUBLISH
    } state_t;
    state_t state;

    logic [7:0] samples [384];
    logic [8:0] sample_index;
    logic [6:0] ctu_x, ctu_y;
    logic [7:0] poc;
    logic has_reference, intra_picture, all_match;
    logic [119:0] top_skip;
    logic left_skip, predicted_picture, last_ctu, finish_pcm;
    logic [3:0] header_index;
    logic [7:0] raw, entropy_byte, idr_byte;
    logic [1:0] zeros;
    logic idr_sample_ready, idr_valid, idr_last;
    logic entropy_valid, entropy_ready, entropy_last;
    logic bin_valid, bin_ready, bin_value, emulation_byte, advance;
    logic [1:0] bin_kind;
    logic [3:0] bin_context;

    assign start_ready = !reset && state == IDLE;
    assign predicted_picture = has_reference && !force_idr && poc != 8'hff;
    assign reference_required = !reset && (state == IDLE ? predicted_picture : !intra_picture);
    assign sample_ready = !reset && (state == LOAD || (state == IDR && idr_sample_ready));
    assign publish_ready = !reset && state == PUBLISH;
    assign last_ctu = ctu_x == 7'd119 && ctu_y == 7'd67;

    assign emulation_byte = state != HEADER && state != IDR && zeros == 2 && raw <= 3;
    assign entropy_ready = byte_ready && !emulation_byte && state != HEADER && state != PCM && state != IDR;
    assign byte_valid = !reset && (state == IDR ? idr_valid :
                        state == HEADER || state == PCM || (state != IDLE && entropy_valid));
    assign byte_data = state == IDR ? idr_byte : emulation_byte ? 8'h03 : raw;
    assign byte_last = byte_valid && (state == IDR ? idr_last : state == WAIT_END && entropy_last && !emulation_byte);
    assign advance = byte_valid && byte_ready && !emulation_byte;
    assign finish_pcm = state == PCM && advance && sample_index == 9'd383;

    hevc_pcm_encoder #(.HEADER_BYTES(HEADER_BYTES), .HEADER_FILE(HEADER_FILE), .PREFIX_FILE(PREFIX_FILE)) idr (
        .clk, .reset, .start_valid(start_valid && start_ready && !predicted_picture), .start_ready(),
        .sample_valid(sample_valid && state == IDR), .sample_ready(idr_sample_ready), .sample_data,
        .byte_valid(idr_valid), .byte_ready(byte_ready && state == IDR), .byte_data(idr_byte), .byte_last(idr_last)
    );
    hevc_cabac_writer writer (
        .clk, .reset, .picture_start(start_valid && start_ready && predicted_picture),
        .picture_predicted(1'b1), .restart(finish_pcm), .bin_valid, .bin_ready, .bin_kind, .bin_context, .bin_value,
        .byte_valid(entropy_valid), .byte_ready(entropy_ready), .byte_data(entropy_byte), .flush_last(entropy_last)
    );

    always_comb begin
        raw = entropy_byte;
        if (state == PCM) raw = samples[sample_index];
        if (state == HEADER) begin
            // Annex B TRAIL_R, PPS 0, one inline L0 reference at delta -1,
            // TMVP disabled, one merge candidate and QP delta -2 from PPS QP26.
            case (header_index)
                4'd0, 4'd1, 4'd2: raw = 0;
                4'd3, 4'd5: raw = 1;
                4'd4: raw = 2;
                4'd6: raw = {5'b11010, poc[7:5]};
                4'd7: raw = {poc[4:0], 3'b001};
                4'd8: raw = 8'h70;
                4'd9: raw = 8'ha5;
                default: raw = 8'h80;
            endcase
        end
        bin_valid = 1;
        bin_kind = 0;
        bin_context = 0;
        bin_value = 1;
        case (state)
            SKIP_FLAG: begin
                bin_context = 4'd5 + 4'(ctu_x != 0 && left_skip) + 4'(ctu_y != 0 && top_skip[ctu_x]);
                bin_value = all_match;
            end
            PRED_MODE: bin_context = 8;
            PART: ;
            PCM_FLAG: bin_kind = 2;
            CTU_END: begin bin_kind = 2; bin_value = last_ctu; end
            FLUSH_PCM, FLUSH_END: bin_kind = 3;
            default: bin_valid = 0;
        endcase
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            has_reference <= 0;
            poc <= 0;
            zeros <= 0;
        end else begin
            if (byte_valid && byte_ready) begin
                if (state == HEADER || state == IDR || byte_data != 0) zeros <= 0;
                else if (zeros != 2) zeros <= zeros + 1'b1;
            end
            case (state)
                IDLE: if (start_valid) begin
                    intra_picture <= !predicted_picture;
                    state <= predicted_picture ? HEADER : IDR;
                    header_index <= 0;
                    ctu_x <= 0;
                    ctu_y <= 0;
                    sample_index <= 0;
                    all_match <= 1;
                    zeros <= 0;
                end
                IDR: if (byte_last && byte_ready) state <= PUBLISH;
                HEADER: if (advance) begin
                    if (header_index == 4'd10) state <= LOAD;
                    else header_index <= header_index + 1'b1;
                end
                LOAD: if (sample_valid) begin
                    samples[sample_index] <= sample_data;
                    all_match <= all_match && sample_data == reference_data;
                    if (sample_index == 9'd383) begin
                        sample_index <= 0;
                        state <= SKIP_FLAG;
                    end else sample_index <= sample_index + 1'b1;
                end
                SKIP_FLAG: if (bin_ready) begin
                    top_skip[ctu_x] <= all_match;
                    left_skip <= all_match;
                    state <= all_match ? CTU_END : PRED_MODE;
                end
                PRED_MODE: if (bin_ready) state <= PART;
                PART: if (bin_ready) state <= PCM_FLAG;
                PCM_FLAG: if (bin_ready) state <= FLUSH_PCM;
                FLUSH_PCM: if (bin_ready) state <= WAIT_PCM;
                WAIT_PCM: if (advance && entropy_last) state <= PCM;
                PCM: if (advance) begin
                    if (finish_pcm) state <= CTU_END;
                    else sample_index <= sample_index + 1'b1;
                end
                CTU_END: if (bin_ready) begin
                    if (last_ctu) state <= FLUSH_END;
                    else begin
                        ctu_x <= ctu_x + 1'b1;
                        if (ctu_x == 7'd119) begin
                            ctu_x <= 0;
                            ctu_y <= ctu_y + 1'b1;
                        end
                        sample_index <= 0;
                        all_match <= 1;
                        state <= LOAD;
                    end
                end
                FLUSH_END: if (bin_ready) state <= WAIT_END;
                WAIT_END: if (byte_last && byte_ready) state <= PUBLISH;
                PUBLISH: if (publish_valid) begin
                    has_reference <= publish_success;
                    if (publish_success) poc <= intra_picture ? 8'd1 : poc + 1'b1;
                    state <= IDLE;
                end
                default: state <= IDLE;
            endcase
        end
    end
endmodule
