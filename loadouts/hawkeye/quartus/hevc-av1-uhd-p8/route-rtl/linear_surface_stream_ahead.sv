// Stream a tightly packed surface while several aligned AXI reads are queued.
// Every accepted burst reserves space for all eight response beats.
module linear_surface_stream_ahead #(
    parameter int FRAME_BYTES = 12441600,
    parameter int WORD_BYTES = 4,
    parameter int READ_WINDOW = 4,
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
    localparam int WindowBits = $clog2(READ_WINDOW + 1);
    localparam int LineCount = READ_WINDOW * 8;
    localparam int LineBits = $clog2(LineCount);

    typedef enum logic [1:0] {IDLE, STREAM, DRAIN, REPORT} state_t;
    state_t state;
    logic [255:0] lines [LineCount];
    logic [LineBits-1:0] read_index, write_index;
    logic [LineBits:0] buffered, reserved;
    logic [WindowBits-1:0] outstanding;
    logic [2:0] beat;
    logic [4:0] offset;
    logic [FrameBits-1:0] bytes_left;
    logic [BurstBits-1:0] bursts_left;
    logic offer;

    wire [5:0] next_offset = {1'b0, offset} + 6'(WORD_BYTES);
    wire [LineBits-1:0] next_index = read_index + 1'b1;
    wire [511:0] pair = {lines[next_index], lines[read_index]};
    wire take_word = word_valid && word_ready;
    wire take_line = take_word && next_offset >= 6'd32;
    wire issue = arvalid && arready;
    wire reply = rvalid && rready;
    wire end_burst = reply && rlast;
    wire malformed = reply && (rresp != 0 || rid != READ_ID || rlast != (beat == 7));
    wire save_line = state == STREAM && reply && !malformed;

    initial begin
        if (FRAME_BYTES < 256 || FRAME_BYTES % 256 != 0 || FRAME_BYTES % WORD_BYTES != 0 ||
            !(WORD_BYTES inside {4, 8, 12}) || !(READ_WINDOW inside {2, 4}))
            $error("read-ahead surface requires aligned samples and a two- or four-burst window");
    end

    assign start_ready = !rst && state == IDLE;
    assign arvalid = !rst && offer;
    assign arlen = 8'd7;
    assign rready = !rst && outstanding != 0;
    assign word_valid = !rst && state == STREAM && buffered != 0 && (next_offset <= 6'd32 || buffered >= 2);
    assign word = pair[8*offset +: 8*WORD_BYTES];
    assign word_last = word_valid && bytes_left == FrameBits'(WORD_BYTES);
    assign done_valid = !rst && state == REPORT;

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
            offer <= 0;
            outstanding <= 0;
            done_error <= 0;
        end else begin
            if (issue) begin
                offer <= 0;
                araddr <= araddr + 33'd256;
                bursts_left <= bursts_left - 1'b1;
            end
            case ({issue, end_burst})
                2'b10: outstanding <= outstanding + 1'b1;
                2'b01: outstanding <= outstanding - 1'b1;
                default: ;
            endcase
            if (reply)
                beat <= rlast ? 0 : beat + 1'b1;
            case ({issue, take_line})
                2'b10: reserved <= reserved + 8;
                2'b01: reserved <= reserved - 1'b1;
                2'b11: reserved <= reserved + 7;
                default: ;
            endcase
            case ({save_line, take_line})
                2'b10: buffered <= buffered + 1'b1;
                2'b01: buffered <= buffered - 1'b1;
                default: ;
            endcase
            if (save_line) begin
                lines[write_index] <= rdata;
                write_index <= write_index + 1'b1;
            end
            if (take_line)
                read_index <= next_index;

            case (state)
                IDLE: if (start_valid) begin
                    done_error <= surface_base[7:0] != 0;
                    state <= surface_base[7:0] == 0 ? STREAM : REPORT;
                    araddr <= surface_base;
                    bytes_left <= FrameBits'(FRAME_BYTES);
                    bursts_left <= BurstBits'(BurstCount);
                    beat <= 0;
                    offset <= 0;
                    buffered <= 0;
                    reserved <= 0;
                    read_index <= 0;
                    write_index <= 0;
                end
                STREAM: begin
                    if (!offer && !malformed && bursts_left != 0 && reserved <= (LineBits+1)'(LineCount - 8))
                        offer <= 1;
                    if (take_word) begin
                        offset <= next_offset[4:0];
                        bytes_left <= bytes_left - FrameBits'(WORD_BYTES);
                        if (word_last)
                            state <= DRAIN;
                    end
                    if (malformed) begin
                        done_error <= 1;
                        state <= DRAIN;
                    end
                end
                // An offered AR remains valid through handshake. Drain all
                // previously accepted bursts through their RLAST after a fault.
                DRAIN: if (!offer && outstanding == 0) state <= REPORT;
                REPORT: if (done_ready) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
