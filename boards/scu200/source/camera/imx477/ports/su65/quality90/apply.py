"""Stage the bounded low-frequency transform and overlap its output with syntax."""
from pathlib import Path
import argparse
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from prepare import replace


def stage(root):
    common = root/"rtl/common"
    for name in ["entropy"] + ([] if (root/"camera").exists() else ["replay"]):
        subprocess.run([sys.executable, "-B", HERE/name/"apply.py", root], check=True)
    worker = common/"av1_block_recon_ddr.sv"
    old = worker.read_text()
    rom = old[old.index("    // BEGIN GENERATED"):old.index("    // END GENERATED")]
    header = old[old.index("    input logic clk"):old.index("    typedef enum")]
    worker.write_text((HERE/"worker.sv").read_text().replace("    // PORTS", header)
                      .replace("    // ROM", rom))
    pic = common/"av1_fixed_picture_encoder.sv"
    # Keep the single-column picture store and packet format. Decouple the
    # worker from the writer using the existing commit/retire protocol.
    replace(pic, "    wire level_ready =", """    localparam bit QUEUE_COEFFS = 1;
    wire level_ready =""")
    for expr in ["PARALLEL_TILES ? tile_input_row_ready", "PARALLEL_TILES || tile_block_finished",
                 "PARALLEL_TILES && state == START_BLOCK", "PARALLEL_TILES ? tile_queue_ready",
                 "if (PARALLEL_TILES) begin : queued"]:
        replace(pic, expr, expr.replace("PARALLEL_TILES", "QUEUE_COEFFS"))
    # A queued writer can fail while the next block is waiting for credit.
    # Let that error abort SELECT even with only one tile. Otherwise the
    # encoder waits in RETIRE forever for a store that never leaves SELECT.
    store = common/"av1_picture_store.sv"
    replace(store, "!(PARALLEL_TILES && abort_picture);", "!abort_picture;")
    replace(store, "SELECT: if (PARALLEL_TILES && abort_picture)", "SELECT: if (abort_picture)")
    replace(pic, ".BLOCK_SLOTS(COEFF_BLOCK_SLOTS)", ".BLOCK_SLOTS(4)")
    queue = common/"av1_tile_coeff_queue.sv"
    # 7 active columns. Q80 clips products to 32767*885, so absolute
    # levels never exceed 442. Sign extend after fetching a complete row.
    replace(queue, '(* ram_style = "block" *) logic [287:0] rows [BLOCK_SLOTS*32];',
            '''(* ram_style = "distributed" *) logic [69:0] rows [BLOCK_SLOTS*32];
    logic [69:0] packed_input, packed_result;
    for (genvar i=0; i<7; i++) begin
        assign packed_input[10*i+:10] = in_row[18*i+:10];
        assign out_row[18*i+:18] = {{8{packed_result[10*i+9]}},packed_result[10*i+:10]};
    end
    assign out_row[287:126] = 0;''')
    replace(queue, "rows[{tail,in_index}] <= in_row;", "rows[{tail,in_index}] <= packed_input;")
    replace(queue, "out_row <= rows", "packed_result <= rows")
    (root/"su65.txt").write_text("quality90 y_eob=28 uv=mean_dc block_slots=4 codec_hz=187500000\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    stage(parser.parse_args().root.resolve(strict=True))
