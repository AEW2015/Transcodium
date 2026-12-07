// 8-bit Main HEVC, all-IDR, 16x16 I_PCM coding units.
// Input is one 16x16 Y block and two 8x8 chroma blocks per coding unit.
// The sequence parameter set supplies the geometry and any conformance crop.
module hevc_pcm_encoder #(
    parameter int HEADER_BYTES = 1,
    parameter string HEADER_FILE = "header.hex",
    parameter string PREFIX_FILE = "prefixes.hex",
    parameter int FRAME_CTUS = 120 * 68
) (
    input logic clk, reset,
    input logic start_valid,
    output logic start_ready,
    input logic sample_valid,
    output logic sample_ready,
    input logic [7:0] sample_data,
    output logic byte_valid,
    input logic byte_ready,
    output logic [7:0] byte_data,
    output logic byte_last
);
    localparam int HEADER_INDEX_WIDTH = HEADER_BYTES > 1 ? $clog2(HEADER_BYTES) : 1;
    localparam int CTU_INDEX_WIDTH = FRAME_CTUS > 1 ? $clog2(FRAME_CTUS) : 1;
    localparam logic [CTU_INDEX_WIDTH-1:0] FINAL_CTU = CTU_INDEX_WIDTH'(FRAME_CTUS - 1);
    localparam logic [8:0] FINAL_SAMPLE = 9'd383;

    typedef enum logic [2:0] {IDLE, HEADER, CABAC_HI, CABAC_LO, SAMPLES, END_HI, END_LO} state_t;
    state_t state;
    logic [7:0] header [HEADER_BYTES];
    logic [15:0] prefixes [64];
    logic [HEADER_INDEX_WIDTH-1:0] header_index;
    logic [5:0] prefix_index;
    logic [CTU_INDEX_WIDTH-1:0] ctu_index;
    logic [8:0] sample_index;
    logic [1:0] zeros;
    logic [7:0] raw;
    logic emulation_byte, advance;

    initial begin
        $readmemh(HEADER_FILE, header);
        $readmemh(PREFIX_FILE, prefixes);
    end

    assign start_ready = !reset && state == IDLE;
    assign byte_valid = !reset && state != IDLE && (state != SAMPLES || sample_valid);
    assign emulation_byte = state != HEADER && zeros == 2 && raw <= 8'h03;
    assign byte_data = emulation_byte ? 8'h03 : raw;
    assign byte_last = byte_valid && state == END_LO && !emulation_byte;
    assign advance = byte_valid && byte_ready && !emulation_byte;
    assign sample_ready = !reset && state == SAMPLES && byte_ready && (!sample_valid || !emulation_byte);

    always_comb begin
        case (state)
            HEADER: raw = header[header_index];
            CABAC_HI: raw = prefixes[prefix_index][15:8];
            CABAC_LO: raw = prefixes[prefix_index][7:0];
            SAMPLES: raw = sample_data;
            END_HI: raw = 8'hfe;
            END_LO: raw = 8'h40;
            default: raw = 0;
        endcase
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            zeros <= 0;
        end else begin
            if (byte_valid && byte_ready) begin
                if (state == HEADER || byte_data != 0) zeros <= 0;
                else zeros <= zeros == 2 ? zeros : zeros + 1'b1;
            end
            case (state)
                IDLE: if (start_valid) begin
                    header_index <= 0;
                    prefix_index <= 0;
                    ctu_index <= 0;
                    sample_index <= 0;
                    zeros <= 0;
                    state <= HEADER;
                end
                HEADER: if (advance) begin
                    if (header_index == HEADER_INDEX_WIDTH'(HEADER_BYTES - 1)) state <= CABAC_HI;
                    else header_index <= header_index + 1'b1;
                end
                CABAC_HI: if (advance) state <= CABAC_LO;
                CABAC_LO: if (advance) state <= SAMPLES;
                SAMPLES: if (advance) begin
                    if (sample_index != FINAL_SAMPLE) begin
                        sample_index <= sample_index + 1'b1;
                    end else if (ctu_index == FINAL_CTU) begin
                        state <= END_HI;
                    end else begin
                        sample_index <= 0;
                        ctu_index <= ctu_index + 1'b1;
                        if (!(&prefix_index)) prefix_index <= prefix_index + 1'b1;
                        state <= CABAC_HI;
                    end
                end
                END_HI: if (advance) state <= END_LO;
                END_LO: if (advance) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
