`timescale 1ns/1ps
// Pitched device-local planar writes and ordered NV12 readback. The memory
// interface transfers one aligned 32-bit word per accepted request.
// The opt-in neutral-chroma caller must prove every visible Cb/Cr sample
// equals 128. Generate those NV12 bytes after draining the committed luma.
module hevc_pitched_picture_io #(
    parameter int WIDTH = 64,
    parameter int HEIGHT = 64,
    parameter int Y_PITCH = 128,
    parameter int C_PITCH = 64,
    parameter int SLOT_STRIDE = 16384,
    parameter bit ELIDE_NEUTRAL_CHROMA = 0,
    parameter bit AVC_ORDER = 0
) (
    input logic clk, reset,
    input logic write_bank,
    input logic primary_valid,
    output logic primary_ready,
    input logic [1:0] primary_plane,
    input logic [12:0] primary_x, primary_y,
    input logic [31:0] primary_data,
    input logic cr_valid,
    output logic cr_ready,
    input logic [12:0] cr_x, cr_y,
    input logic [31:0] cr_data,

    input logic drain_start, drain_active, drain_bank,
    output logic pixel_valid,
    input logic pixel_ready,
    output logic [31:0] pixel_data,
    output logic pixel_uv, pixel_last,

    output logic write_valid,
    input logic write_ready,
    output logic [31:0] write_addr, write_data,
    output logic read_valid,
    input logic read_ready,
    output logic [31:0] read_addr,
    input logic read_rsp_valid,
    output logic read_rsp_ready,
    input logic [31:0] read_rsp_data
);
    localparam int LUMA_WORDS = WIDTH*HEIGHT/4;
    localparam int FRAME_WORDS = LUMA_WORDS*3/2;
    localparam int INDEX_BITS = $clog2(FRAME_WORDS+1);
    localparam int CB_BASE = Y_PITCH * HEIGHT;
    localparam int CR_BASE = CB_BASE + C_PITCH * (HEIGHT/2);
    localparam int READ_CREDITS = 8;
    localparam int OFFSET_BITS = $clog2(SLOT_STRIDE);
    localparam int COLUMN_BITS = $clog2(WIDTH);

    logic turn_cr, write_locked, locked_cr, choose_cr;
    logic [31:0] primary_addr, cr_addr, write_base, read_base;
    logic [INDEX_BITS-1:0] read_index, response_index, output_index;
    logic [INDEX_BITS-1:0] response_chroma_index, output_chroma_index;
    logic [OFFSET_BITS-1:0] luma_offset, cb_offset, cr_offset;
    logic [COLUMN_BITS-1:0] byte_column;
    logic [$clog2(READ_CREDITS+1)-1:0] outstanding;
    logic read_uv, read_cr, read_accept, read_response;
    logic response_uv, response_cr, response_pushes;
    logic [31:0] saved_cb;
    logic [63:0] packed_uv, output_fifo [0:3];
    logic [1:0] fill_index, take_index;
    logic [2:0] occupancy;
    logic push, pop;

    assign write_base = write_bank ? 32'(SLOT_STRIDE) : 32'd0;
    assign primary_addr = primary_plane == 0 ?
                          32'(primary_y*Y_PITCH) + 32'(primary_x) :
                          (primary_plane == 1 ? 32'(CB_BASE) : 32'(CR_BASE)) +
                          32'(primary_y*C_PITCH) + 32'(primary_x);
    assign cr_addr = 32'(CR_BASE) + 32'(cr_y*C_PITCH) + 32'(cr_x);
    assign choose_cr = write_locked ? locked_cr : cr_valid && (!primary_valid || turn_cr);
    assign write_addr = write_base + (choose_cr ? cr_addr : primary_addr);
    assign write_data = choose_cr ? cr_data : primary_data;
    assign write_valid = !reset && (choose_cr ? cr_valid : primary_valid);
    assign primary_ready = !reset && write_ready && !choose_cr;
    assign cr_ready = !reset && write_ready && choose_cr;

    always_ff @(posedge clk) begin
        if (reset) begin
            turn_cr <= 0;
            write_locked <= 0;
        end else if (write_valid) begin
            write_locked <= !write_ready;
            if (write_ready)
                turn_cr <= !choose_cr;
            else
                locked_cr <= choose_cr;
        end
    end

    if (AVC_ORDER) begin : macroblocks
        pitched_avc_pcm_read #(
            .WIDTH(WIDTH), .HEIGHT(HEIGHT), .Y_PITCH(Y_PITCH), .C_PITCH(C_PITCH), .SLOT_STRIDE(SLOT_STRIDE)
        ) reader (
            .clk, .reset, .drain_start, .drain_active, .drain_bank,
            .pixel_valid, .pixel_ready, .pixel_data, .pixel_uv, .pixel_last,
            .read_valid, .read_ready, .read_addr, .read_rsp_valid, .read_rsp_ready, .read_rsp_data
        );
    end else begin : raster
        assign read_base = drain_bank ? 32'(SLOT_STRIDE) : 32'd0;
        assign read_uv = read_index >= INDEX_BITS'(LUMA_WORDS);
        assign read_cr = read_index[0] ^ 1'(LUMA_WORDS);
        assign read_addr = read_base + 32'(read_uv ? (read_cr ? cr_offset : cb_offset) : luma_offset);
        assign read_valid = !reset && drain_active && read_index < INDEX_BITS'(ELIDE_NEUTRAL_CHROMA ? LUMA_WORDS : FRAME_WORDS) &&
                            outstanding < READ_CREDITS;
        assign read_accept = read_valid && read_ready;
        assign read_response = read_rsp_valid && read_rsp_ready;

        assign response_chroma_index = response_index - INDEX_BITS'(LUMA_WORDS);
        assign response_uv = response_index >= INDEX_BITS'(LUMA_WORDS);
        assign response_cr = response_chroma_index[0];
        assign response_pushes = !response_uv || response_cr;
        assign packed_uv = {read_rsp_data[31:24],saved_cb[31:24],read_rsp_data[23:16],saved_cb[23:16],
                            read_rsp_data[15:8],saved_cb[15:8],read_rsp_data[7:0],saved_cb[7:0]};
        assign read_rsp_ready = !reset && drain_active && outstanding != 0 &&
                                (!response_pushes || occupancy < 4 || pop);
        assign push = read_rsp_valid && read_rsp_ready && response_pushes;

        assign output_chroma_index = output_index - INDEX_BITS'(LUMA_WORDS);
        assign pixel_uv = output_index >= INDEX_BITS'(LUMA_WORDS);
        assign pixel_last = output_index == INDEX_BITS'(FRAME_WORDS-1);
        assign pixel_data = pixel_uv && ELIDE_NEUTRAL_CHROMA ? 32'h80808080 :
                            pixel_uv && output_chroma_index[0] ?
                            output_fifo[take_index][63:32] : output_fifo[take_index][31:0];
        assign pixel_valid = !reset && drain_active &&
                             (ELIDE_NEUTRAL_CHROMA && pixel_uv ? output_index < INDEX_BITS'(FRAME_WORDS) :
                                                               occupancy != 0);
        assign pop = pixel_valid && pixel_ready && (!pixel_uv || !ELIDE_NEUTRAL_CHROMA && output_chroma_index[0]);

        always_ff @(posedge clk) begin
            if (reset || drain_start) begin
                read_index <= 0;
                luma_offset <= 0;
                cb_offset <= OFFSET_BITS'(CB_BASE);
                cr_offset <= OFFSET_BITS'(CR_BASE);
                byte_column <= 0;
                outstanding <= 0;
                response_index <= 0;
                output_index <= 0;
                fill_index <= 0;
                take_index <= 0;
                occupancy <= 0;
            end else begin
                if (read_accept) begin
                    read_index <= read_index + 1'b1;
                    // Advance only after a request handshakes. Both chroma
                    // planes share a column and advance after the Cr request.
                    if (!read_uv) begin
                        if (byte_column == COLUMN_BITS'(WIDTH-4)) begin
                            luma_offset <= luma_offset + OFFSET_BITS'(Y_PITCH-WIDTH+4);
                            byte_column <= 0;
                        end else begin
                            luma_offset <= luma_offset + OFFSET_BITS'(4);
                            byte_column <= byte_column + COLUMN_BITS'(4);
                        end
                    end else if (read_cr) begin
                        if (byte_column == COLUMN_BITS'(WIDTH/2-4)) begin
                            cb_offset <= cb_offset + OFFSET_BITS'(C_PITCH-WIDTH/2+4);
                            cr_offset <= cr_offset + OFFSET_BITS'(C_PITCH-WIDTH/2+4);
                            byte_column <= 0;
                        end else begin
                            cb_offset <= cb_offset + OFFSET_BITS'(4);
                            cr_offset <= cr_offset + OFFSET_BITS'(4);
                            byte_column <= byte_column + COLUMN_BITS'(4);
                        end
                    end
                end
                case ({read_accept, read_response})
                    2'b10: outstanding <= outstanding + 1'b1;
                    2'b01: outstanding <= outstanding - 1'b1;
                    default: ;
                endcase
                if (read_response) begin
                    response_index <= response_index + 1'b1;
                    if (response_uv && !response_cr)
                        saved_cb <= read_rsp_data;
                end
                if (push) begin
                    output_fifo[fill_index] <= response_uv ? packed_uv : {32'd0,read_rsp_data};
                    fill_index <= fill_index + 1'b1;
                end
                if (pixel_valid && pixel_ready)
                    output_index <= output_index + 1'b1;
                if (pop)
                    take_index <= take_index + 1'b1;
                case ({push,pop})
                    2'b10: occupancy <= occupancy + 1'b1;
                    2'b01: occupancy <= occupancy - 1'b1;
                    default: ;
                endcase
            end
        end
    end
endmodule


// Fetch the 384 bytes of each AVC I_PCM macroblock in Y, Cb, Cr order.
// The SPS crops the bottom of the coded frame. Replicate the last visible
// row when reading those padded samples, so the DDR surface stores no padding.
module pitched_avc_pcm_read #(
    parameter int WIDTH = 1920,
    parameter int HEIGHT = 1080,
    parameter int Y_PITCH = 2048,
    parameter int C_PITCH = 1024,
    parameter int SLOT_STRIDE = 16*1024*1024
) (
    input logic clk, reset, drain_start, drain_active, drain_bank,
    output logic pixel_valid,
    input logic pixel_ready,
    output logic [31:0] pixel_data,
    output logic pixel_uv, pixel_last,
    output logic read_valid,
    input logic read_ready,
    output logic [31:0] read_addr,
    input logic read_rsp_valid,
    output logic read_rsp_ready,
    input logic [31:0] read_rsp_data
);
    localparam int COLS = WIDTH / 16;
    localparam int ROWS = (HEIGHT + 15) / 16;
    localparam int X_BITS = $clog2(COLS);
    localparam int Y_BITS = $clog2(ROWS);
    localparam int CB_BASE = HEIGHT * Y_PITCH;
    localparam int CR_BASE = CB_BASE + HEIGHT / 2 * C_PITCH;

    logic [X_BITS-1:0] mb_x;
    logic [Y_BITS-1:0] mb_y;
    logic [1:0] plane, word_x;
    logic [3:0] row;
    logic pending, finished;
    logic last_response, chroma_response;

    wire chroma = plane != 0;
    wire row_end = word_x == (chroma ? 1 : 3);
    wire plane_end = row_end && row == (chroma ? 7 : 15);
    wire block_end = plane_end && plane == 2;
    wire last_word = block_end && mb_x == X_BITS'(COLS - 1) && mb_y == Y_BITS'(ROWS - 1);
    wire [31:0] raw_y = (32'(mb_y) << (chroma ? 3 : 4)) + 32'(row);
    wire [31:0] last_y = chroma ? HEIGHT / 2 - 1 : HEIGHT - 1;
    wire [31:0] y = raw_y > last_y ? last_y : raw_y;
    wire [31:0] column = (32'(mb_x) << (chroma ? 3 : 4)) + (32'(word_x) << 2);
    wire [31:0] slot = drain_bank ? 32'(SLOT_STRIDE) : 0;
    wire issue = read_valid && read_ready;
    wire take = pixel_valid && pixel_ready;

    assign read_addr = slot + column + (chroma ? (plane == 1 ? CB_BASE : CR_BASE) + y * C_PITCH : y * Y_PITCH);
    assign read_valid = !reset && drain_active && !finished && (!pending || take);
    assign pixel_valid = !reset && drain_active && pending && read_rsp_valid;
    assign pixel_data = read_rsp_data;
    assign pixel_uv = chroma_response;
    assign pixel_last = last_response;
    assign read_rsp_ready = !reset && drain_active && pending && pixel_ready;

    always_ff @(posedge clk) begin
        if (reset || drain_start) begin
            mb_x <= 0;
            mb_y <= 0;
            plane <= 0;
            word_x <= 0;
            row <= 0;
            pending <= 0;
            finished <= 0;
            last_response <= 0;
            chroma_response <= 0;
        end else begin
            if (take || issue) pending <= issue;
            if (issue) begin
                last_response <= last_word;
                chroma_response <= chroma;
                if (last_word) finished <= 1;
                if (row_end) begin
                    word_x <= 0;
                    if (plane_end) begin
                        row <= 0;
                        if (block_end) begin
                            plane <= 0;
                            if (mb_x == X_BITS'(COLS - 1)) begin
                                mb_x <= 0;
                                mb_y <= mb_y + 1'b1;
                            end else mb_x <= mb_x + 1'b1;
                        end else plane <= plane + 1'b1;
                    end else row <= row + 1'b1;
                end else word_x <= word_x + 1'b1;
            end
        end
    end
endmodule
