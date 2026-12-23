"""Apply local modifications to the standalone CertusPro-NX worker and scheduler."""
from pathlib import Path
here = Path(__file__).resolve().parent
rtl = here.parent.parent / "rtl"
dest = here / "gen"
dest.mkdir(exist_ok=True)
def replace(a,b):
    global s
    assert s.count(a) == 1, a
    s=s.replace(a,b)

s = (rtl / "su65_anchor_worker.sv").read_text()
replace("module su65_anchor_worker","module last_worker")
replace("input logic [359:0] reference_levels,", """input logic [127:0] previous [0:15],
    output logic [127:0] updated,
    output logic [3:0] update_x,
    output logic update_valid,""")
replace("logic [127:0] src_q;","logic [143:0] src_q;")
replace("src_q <= pixels;", """for (int x=0; x<16; x++) begin
            // Memory is column-major. Select a row for the source transpose.
            src_q[9*x+:9] <= {1'b0,pixels[8*x+:8]} -
                {1'b0,(inter ? previous[x][load_y*8+:8] : dc_pixel)};
        end""")
replace("wire [7:0] store_dc = dc_pixel;","")
replace("$signed(residual_column[b]) - $signed({1'b0,store_dc})","residual_column[b]")
replace("{1'b0,src_q[b*8+:8]}","src_q[b*9+:9]")
replace("wire single_column = !horizontal_ac;", """// Every column of LAST has its own clipped prediction.
    wire single_column = 1'b0;""")
replace("""    // This variant implements key pictures. The unchanged ports permit
    // replacing the generic worker in a top that ties inter low.""","    // The host selects the key cadence and invalidation policy.")
replace("    wire keep_uv =", """    // Register reconstructed columns before publication to the write FIFO.
    function automatic logic [7:0] add_clip(input logic signed [12:0] d,
                                            input logic [7:0] p);
        logic signed [13:0] total;
        total = 14'(d) + $signed({6'b0,p});
        return total < 0 ? 8'd0 : total > 255 ? 8'd255 : total[7:0];
    endfunction
    always_ff @(posedge clk) begin
        update_valid <= !reset && state == INVERSE && i_out;
        if (state == INVERSE && i_out) begin
            update_x <= retired;
            for (int y=0; y<16; y++)
                updated[y*8+:8] <= add_clip(delta[y],
                    inter ? previous[retired][y*8+:8] : dc_pixel);
        end
    end

    wire keep_uv =""")
(dest / 'last_worker.sv').write_text(s)
s = (rtl / "su65_av1_stream.sv").read_text()
s = '''`timescale 1ns/1ps
// Native-resolution key and chained LAST encoder. No image scaler.
module last_stream (
    input logic key,
    input logic [4:0] sb_x_last, sb_y_last,
    input logic [15:0] step_q12,
    input logic [127:0] rd_data,
    input logic rd_valid, wr_ready,
    output logic rd_ready, wr_valid,
    output logic [127:0] wr_data,
''' + s[s.index("    input logic coarse,"):]
replace("5'(WIDTH/64-1)", "sb_x_last")
s=s.replace("5'(HEIGHT/64-1)", "sb_y_last")
s=s[:s.index('    wire [359:0] reference_levels;')]+'''    // One previous and one replacement record. External RAM sends
    // exactly 17 beats per block in Morton order for inter pictures.
    // Output credit holds dispatch until the previous write has drained.
    logic [127:0] previous [0:15], replacement [0:15];
    logic [15:0] uv_in, uv_out;
    logic [4:0] reads, writes;
    logic pending;
    wire [3:0] update_x;
    wire [127:0] updated;
    wire update_valid;
    assign rd_ready = !pipe_reset && !key && state == SELECT_BLOCK && reads < 17;
    assign wr_valid = pending && !pipe_reset;
    assign wr_data = writes == 16 ? {112'b0,uv_out} : replacement[writes[3:0]];
    assign byte_key = key;
    assign anchor_ready = !pending && (key || reads == 17);
    assign cache_busy = pending;
    wire [7:0] worker_dc = key ? dc_pixel : (plane == 1 ? uv_in[7:0] : uv_in[15:8]);
    wire block_changed;
    always_ff @(posedge clk) begin
        if (pipe_reset) begin
            reads <= 0;
            writes <= 0;
            pending <= 0;
        end else begin
            if (rd_valid && rd_ready) begin
                if (reads == 16) uv_in <= rd_data[15:0];
                else previous[reads[3:0]] <= rd_data;
                reads <= reads + 1'b1;
            end
            if (update_valid) replacement[update_x] <= updated;
            if (state == TRANSFORM && worker_done && chroma) begin
                if (plane == 1) uv_out[7:0] <= bottom_sum[10:3];
                else uv_out[15:8] <= bottom_sum[10:3];
            end
            if (state == COMMIT) begin
                reads <= 0;
                writes <= 0;
                pending <= 1;
            end else if (wr_valid && wr_ready) begin
                if (writes == 16) pending <= 0;
                else writes <= writes + 1'b1;
            end
        end
    end

    // Causal byte feedback in 1/4096 byte units. The host supplies the
    // slope from the selected geometry and nominal frame duration.
    logic [15:0] actual;
    logic [27:0] target;
    logic signed [28:0] excess;
    logic [3:0] rate_diagonal;
    wire [3:0] pressure = excess[28] ? 0 :
        excess >= 29'sd917504 ? 4'd14 : excess[19:16];
    always_ff @(posedge clk) begin
        if (pipe_reset || state == START_TILE) begin
            actual <= 0;
            target <= 0;
            excess <= 0;
            rate_diagonal <= 0;
        end else begin
            if (tile_valid && output_free && !failed) actual <= actual + 1'b1;
            excess <= $signed({1'b0,actual,12'b0}) - $signed({1'b0,target});
            if (dispatch && queue_ready) begin
                target <= target + {12'd0,step_q12};
                rate_diagonal <= rate_force_minimal || {4'b0,actual} >= rate_tile_budget ?
                    4'd15 : pressure;
            end
        end
    end

    last_worker #(.QINDEX(120), .STREAM_ID(1)) worker ''' + s[s.index('(.coarse,.f_request,'):]
replace(".reference_levels,", ".previous, .update_valid, .update_x, .updated,")
replace(".TILE_WIDTH(WIDTH)",".TILE_WIDTH(1920)")
(dest / 'last_stream.sv').write_text(s)
