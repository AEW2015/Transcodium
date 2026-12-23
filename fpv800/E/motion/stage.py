"""Add an addressed LAST, 6-row search and source adapter to a fresh D RTL copy."""
from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def original(path, expected):
    if sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError(f"Unexpected baseline {path}")
    return path.read_text()


def sub(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"Expected exactly one {old!r}")
    return text.replace(old, new)


def paired_store(text):
    text = sub(text, 'module last_ram(', '''module last_pairs(
    input logic [14:0] released,
    input logic req_valid,
    output logic req_ready,
    input logic [9:0] req_pair,''')
    text = sub(text, '    assign wr_ready = !frame_reset && written < words;', '''    // A paired fetch starts at beat 17 * pair in both physical banks.
    // Completion of that pair precedes the next request. Writes retain C's
    // sequential Morton order, gated by complete predictor delivery.
    logic [5:0] remaining;
    assign req_ready = !frame_reset && !key && remaining == 0 && outstanding == 0 && issued < words;
    assign wr_ready = !frame_reset && written < words && (key || written < released);''')
    text = sub(text, 'wire fetch = !frame_reset && !key && issued < words &&',
               'wire fetch = !frame_reset && !key && remaining != 0 &&')
    text = sub(text, '            issued <= 0;', '''            remaining <= 0;
            issued <= 0;''')
    text = sub(text, '            if (fetch) begin', '''            if (req_ready && req_valid) begin
                ra <= {req_pair,4'b0} + 14'(req_pair);
                remaining <= 34;
            end
            if (fetch) begin
                remaining <= remaining - 1'b1;''')
    return sub(text, '            if (put && !key && written >= consumed)', '''            if (req_ready && req_valid && (rbank || rb != 0 || req_pair >= (small_frame ? 480 : 896)))
                $fatal(1,"bad pair request");
            if (put && !key && written >= consumed)''')


def selector(text):
    # The previous selector masked the last 6 luma columns at 854x480.
    # 640x360 also has an 8-row partial bottom block.
    text = sub(text, 'input logic [4:0] visible_cols,', 'input logic [4:0] visible_cols, visible_rows,')
    text = sub(text, 'logic [4:0] width;', 'logic [4:0] width, height;')
    text = sub(text, '!include_col ? 0', '(!include_col || k >= height) ? 0')
    text = sub(text, 'width <= visible_cols;', 'width <= visible_cols; height <= visible_rows;')
    return sub(text, "threshold <= (16'(visible_cols) * 16'(min_gain_per_sample)) << 4;",
               """threshold <= (16'(visible_cols) * 16'(min_gain_per_sample))
                        << (visible_rows == 8 ? 3 : 4);""")


def source(text):
    text = sub(text, '    input logic clk, reset,', '''    input logic motion_enable, src_ready,
    output logic src_valid,
    output logic [127:0] src_row,
    input logic clk, reset,''')
    text = sub(text, '    for (genvar i=0;', '''    // Priority goes to the codec's original read stage. The search uses
    // spare cycles of that same port. Two credits include the outstanding
    // synchronous read. Its matching row is saved even if the codec preempts
    // the following cycle or the selector stops accepting source rows.
    logic [12:0] search_block;
    logic [3:0] search_row;
    logic [127:0] entries [0:1];
    logic head, tail, search_q;
    logic [1:0] occupancy;
    assign src_valid = !reset && occupancy != 0;
    assign src_row = entries[head];
    wire pop = src_valid && src_ready;
    wire [2:0] reserved = 3'(occupancy) + 3'(search_q);
    wire search = !reset && motion_enable && !reading && search_block != filled &&
                  (reserved < 2 || pop);
    wire [7:0] fetch_addr = reading ? {rd,row} : {search_block[3:0],search_row};
    always_ff @(posedge clk) begin
        if (reset) begin
            search_block <= 0; search_row <= 0; search_q <= 0;
            head <= 0; tail <= 0; occupancy <= 0;
        end else begin
            search_q <= search;
            if (search) begin
                search_row <= search_row+1'b1;
                if (&search_row) search_block <= search_block+1'b1;
            end
            occupancy <= occupancy + 2'(search_q) - 2'(pop);
            if (search_q) begin entries[tail] <= fetched; tail <= !tail; end
            if (pop) head <= !head;
`ifdef VERILATOR
            if (reserved > 2 || (search && (search_block < retired || search_block >= filled)))
                $fatal(1,"search source credit violation");
`endif
        end
    end
    for (genvar i=0;''')
    return sub(text, 'if (reading) fetched[i*32+:32] <= ram[{rd,row}];',
               'if (reading || search) fetched[i*32+:32] <= ram[fetch_addr];')


def ingress(text, threshold, center):
    text = sub(text, '    last_ram memory (.clk,.frame_reset(lane_reset),.key,.small_frame(!id[56]),',
               f'''    wire [3:0] selected;
    wire [15:0] baseline_sad, best_sad, selected_sad;
    wire [127:0] src_row;
    wire src_valid, src_ready;
    wire motion_enable = 1'b{int(not center)};
    motion_last memory (.clk,.frame_reset(lane_reset),.key,.small_frame(!id[56]),
        .motion_enable,.min_gain_per_sample(8'd{threshold}),.src_valid,.src_ready,.src_row,
        .selected,.baseline_sad,.best_sad,.selected_sad,''')
    return sub(text, '    strip_store source (', '''    strip_store source (
        .motion_enable(motion_enable && !key),.src_valid,.src_ready,.src_row,''')

def apply(directory, threshold=1, center=False):
    rtl = Path(directory).resolve()
    if any((ROOT/p).resolve() in rtl.parents for p in 'ABCD'):
        raise ValueError('Use a private copy of the input RTL')
    if not 0 <= threshold <= 255:
        raise ValueError('Threshold must fit in eight unsigned bits')
    c = ROOT / 'C'
    ram = original(rtl/'last_ram.sv', 'd1b6c3d7495a195c9f036bb3a6d228ed44510eedb529f82255cfd4e11ca446fc')
    sad = original(c/'motion/aligned_sad.sv', 'dc9858fb93ea69c3e8f2ea5f4f360dca1d0d733370c632705525509d3d516d41')
    ring = original(rtl/'strip_store.sv', 'f95c9c1fb9a0c17a114e95d9fd8d5d47ef7a91862c975530a5dfc75b3c2665dd')
    wrapper = original(rtl/'ingress_pair.sv', 'b2cf2e518c95217b1b4c4a9202c660259c72a87f183812243b08a4cce303dafa')
    new = {'last_ram.sv': paired_store(ram), 'aligned_sad.sv': selector(sad),
           'motion_cache.sv': (HERE/'motion_cache.sv').read_text(),
           'motion_last.sv': (HERE/'motion_last.sv').read_text(),
           'strip_store.sv': source(ring), 'ingress_pair.sv': ingress(wrapper, threshold, center),
           'rtl.f': sub((rtl/'rtl.f').read_text(), 'last_ram.sv\n',
                        'last_ram.sv\naligned_sad.sv\nmotion_cache.sv\nmotion_last.sv\n')}
    for name, content in new.items():
        (rtl / name).write_text(content)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('rtl_directory')
    parser.add_argument('--threshold', type=int, default=1)
    parser.add_argument('--center', action='store_true')
    args = parser.parse_args()
    apply(args.rtl_directory, args.threshold, args.center)
