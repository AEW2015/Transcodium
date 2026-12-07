// Stream an aligned, tightly packed surface from one read burst at a time.
// The consumer may take 4- or 8-byte encoder inputs or 12-byte scaler inputs.
module linear_surface_stream #(
    parameter int FRAME_BYTES = 5529600,
    parameter int WORD_BYTES = 4,
    parameter logic [6:0] READ_ID = 7'd2
) (
    input  logic clk, rst,
    input  logic start_valid,
    output logic start_ready,
    input  logic [32:0] surface_base,
    output logic arvalid,
    input  logic arready,
    output logic [32:0] araddr,
    output logic [7:0] arlen,
    input  logic rvalid, rlast,
    output logic rready,
    input  logic [1:0] rresp,
    input  logic [6:0] rid,
    input  logic [255:0] rdata,
    output logic word_valid, word_last,
    input  logic word_ready,
    output logic [8*WORD_BYTES-1:0] word,
    output logic done_valid, done_error,
    input  logic done_ready
);
    localparam int FrameBits = $clog2(FRAME_BYTES + 1);
    localparam int BurstCount = FRAME_BYTES / 256;
    localparam int BurstBits = $clog2(BurstCount + 1);
    typedef enum logic [1:0] {IDLE, STREAM, DRAIN, REPORT} state_t;
    state_t state;
    logic [255:0] lines [2];
    logic wr_index, rd_index;
    logic [1:0] depth;
    logic [4:0] offset;
    logic [3:0] burst_left;
    logic [FrameBits-1:0] bytes_left;
    logic [BurstBits-1:0] bursts_left;

    wire [5:0] next_offset = {1'b0, offset} + 6'(WORD_BYTES);
    wire need_next = next_offset > 6'd32;
    wire take_word = word_valid && word_ready;
    wire take_line = take_word && next_offset >= 6'd32;
    wire take_response = rvalid && rready;
    wire valid_response = rresp == 0 && rid == READ_ID && rlast == (burst_left == 1);
    wire enqueue = state == STREAM && take_response && valid_response;
    wire [511:0] pair = {lines[~rd_index], lines[rd_index]};

    initial begin
        if (FRAME_BYTES < 256 || FRAME_BYTES % 256 != 0 || FRAME_BYTES % WORD_BYTES != 0 ||
            !(WORD_BYTES inside {4, 8, 12}))
            $error("linear surface requires 256-byte and sample-word alignment");
    end

    assign start_ready = !rst && state == IDLE;
    assign arvalid = !rst && state == STREAM && bursts_left != 0 && burst_left == 0;
    assign arlen = 8'd7;
    assign rready = !rst && (state == DRAIN || (state == STREAM && burst_left != 0 && depth < 2));
    assign word_valid = !rst && state == STREAM && depth != 0 && (!need_next || depth == 2);
    assign word = pair[8*offset +: 8*WORD_BYTES];
    assign word_last = word_valid && bytes_left == FrameBits'(WORD_BYTES);
    assign done_valid = !rst && state == REPORT;

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
            done_error <= 0;
        end else begin
            case (state)
                IDLE: if (start_valid) begin
                    done_error <= surface_base[7:0] != 0;
                    state <= surface_base[7:0] == 0 ? STREAM : REPORT;
                    araddr <= surface_base;
                    bytes_left <= FrameBits'(FRAME_BYTES);
                    bursts_left <= BurstBits'(BurstCount);
                    burst_left <= 0;
                    offset <= 0;
                    depth <= 0;
                    wr_index <= 0;
                    rd_index <= 0;
                end
                STREAM: begin
                    if (arvalid && arready) begin
                        araddr <= araddr + 33'd256;
                        bursts_left <= bursts_left - 1'b1;
                        burst_left <= 8;
                    end
                    if (take_response) begin
                        if (!valid_response) begin
                            done_error <= 1;
                            state <= rlast ? REPORT : DRAIN;
                        end else begin
                            burst_left <= burst_left - 1'b1;
                            lines[wr_index] <= rdata;
                            wr_index <= ~wr_index;
                        end
                    end
                    if (take_word) begin
                        offset <= next_offset[4:0];
                        bytes_left <= bytes_left - FrameBits'(WORD_BYTES);
                        if (take_line)
                            rd_index <= ~rd_index;
                        if (word_last)
                            state <= REPORT;
                    end
                    case ({enqueue, take_line})
                        2'b10: depth <= depth + 1'b1;
                        2'b01: depth <= depth - 1'b1;
                        default: ;
                    endcase
                end
                DRAIN: if (take_response && rlast) state <= REPORT;
                REPORT: if (done_ready) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
