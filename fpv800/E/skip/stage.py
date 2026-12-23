#!/usr/bin/env python3
"""Patch D's generated RTL for true inter block skip. Call apply(path_to_rtl)."""
from pathlib import Path
import argparse
import hashlib


def sub(text, old, new):
    if text.count(old)!=1:
        raise ValueError(f'expected one occurrence of {old!r}')
    return text.replace(old,new)


def queue(s):
    s=sub(s,'    output logic out_block_valid,','''    input logic allow_skip,
    output logic out_block_skip,
    output logic out_block_valid,''')
    s=sub(s,'    logic [21:0] position [BLOCK_SLOTS];','''    // Capture coefficient presence only on writes to the actual packed
    // queue. The 16 Y rows and the U,V DC rows all participate. The first
    // row initializes every lane. A reused slot cannot leak its old flags.
    logic [7:0] retained_nonzero [BLOCK_SLOTS];
    for (genvar lane=0; lane<8; lane++) begin : nz
        always_ff @(posedge clk) if (in_row_valid && in_row_ready)
            retained_nonzero[tail][lane] <= (|packed_input[10*lane+:10]) ||
                (in_index != 0 && retained_nonzero[tail][lane]);
    end
    assign out_block_skip = allow_skip && !(|retained_nonzero[head]);
    logic [21:0] position [BLOCK_SLOTS];''')
    # Keep declarations before use for all HDL frontends.
    s=sub(s,'    logic [POINTER_WIDTH-1:0] head, tail;\n','')
    s=sub(s,'    logic [4:0] in_index, out_index;\n','')
    s=sub(s,'    // Capture coefficient presence','''    logic [POINTER_WIDTH-1:0] head, tail;
    logic [4:0] in_index, out_index;
    // Capture coefficient presence''')
    s=sub(s,'''                reading <= 1;
                read_complete <= 0;''','''                // Skip keeps ownership of the head until syntax retirement,
                // while inhibiting every coefficient fetch for this block.
                reading <= 1;
                read_complete <= out_block_skip;''')
    s=sub(s,'                head <= head + 1\'b1;',"""                out_row_valid <= 0;
                head <= head + 1'b1;""")
    return s


def stream(s):
    s=sub(s,'    av1_tile_coeff_queue #','    wire syntax_skip;\n    av1_tile_coeff_queue #')
    s=sub(s,'        .out_block_valid(queued),','''        .allow_skip(!byte_key), .out_block_skip(syntax_skip),
        .out_block_valid(queued),''')
    return sub(s,'        .block_x(syntax_x),','        .block_skip(syntax_skip), .block_x(syntax_x),')


def tile(s):
    s=sub(s,'    input logic block_valid,','    input logic block_valid, block_skip,')
    s=sub(s,'GLOBALMV, COEFF } state_t;','GLOBALMV, COEFF, SKIP_DONE } state_t;')
    s=sub(s,'    wire [1:0] partition_ctx',"""    // AV1 skip_txfm contexts count skipped coding blocks above and
    // to the left. Boundary gating isolates prior rows, tiles and frames.
    logic skip_block;
    logic skip_above [BLOCK_COLS], skip_left [4];
    wire [1:0] skip_neighbors = {1'b0, y != 0 && skip_above[col]} +
                                {1'b0, x != 0 && skip_left[local_row]};
    wire [1:0] partition_ctx""")
    s=sub(s,'    assign block_done = state == COEFF && plane == 2 && coefficient_done;',
          '''    assign block_done = plane == 2 && ((state == COEFF && coefficient_done) || state == SKIP_DONE);''')
    s=sub(s,'            SKIP: mode_address = MODE_BLOCK_SKIP;',"""            SKIP: begin
                case (skip_neighbors)
                    1: mode_address = 10'd544;
                    2: mode_address = 10'd545;
                    default: mode_address = MODE_BLOCK_SKIP;
                endcase
                mode_symbol = {3'b0,skip_block};
            end""")
    s=sub(s,'                    x <= block_x;',"""                    skip_block <= !key && block_skip;
                    x <= block_x;""")
    s=sub(s,'                SKIP: if (mode_fire) state <= key ? INTRA_Y : INTER_FLAG;','''                SKIP: if (mode_fire) begin
                    skip_above[col] <= skip_block;
                    skip_left[local_row] <= skip_block;
                    state <= key ? INTRA_Y : INTER_FLAG;
                end''')
    s=sub(s,'''                GLOBALMV: if (mode_fire) state <= COEFF;
                COEFF: begin''','''                GLOBALMV: if (mode_fire) state <= skip_block ? SKIP_DONE : COEFF;
                // A skipped block still emits its reference and motion mode.
                // Retire empty Y/U/V coefficient contexts through the same
                // write port, one plane per clock. saved_context starts at 0.
                SKIP_DONE, COEFF: begin''')
    return sub(s,'                    if (coefficient_done) begin','                    if (state == SKIP_DONE || coefficient_done) begin')


def cdf(s):
    # 16x16 PART16 always uses 516. Reuse two unaddressed partition
    # contexts, with one independent active CDF and count per skip context.
    s=sub(s,"""            10'd517: base_of = 9'd292;
            10'd518: base_of = 9'd297;""","""            // Fixed PART16 emits 516 only. Repurpose unused 517/518
            // seed rows as skip_txfm contexts 1 and 2 for this tile.
            10'd544: base_of = 9'd292;
            10'd545: base_of = 9'd297;""")
    for location,old,threshold in ((292,'3e6f02a6ee10b',16515),(297,'44f902615eada',4576)):
        s=sub(s,f"words[{location}] = 51'h{old};",
              f"words[{location}] = 51'h{32768-threshold:013x}; // skip_txfm inverse CDF, count 0")
    return s


def apply(rtl_path):
    rtl=Path(rtl_path).resolve()
    # Only modify generated copies of the four modules.
    if rtl==(Path(__file__).resolve().parents[3]/'rtl').resolve():
        raise ValueError('stage a private RTL copy first')
    patches={'av1_tile_coeff_queue.sv':queue, 'last_stream.sv':stream,
             'av1_fixed_tile.sv':tile, 'av1_cdf_bank.sv':cdf}
    generated={rtl/k:f((rtl/k).read_text()) for k,f in patches.items()}
    for path,text in generated.items():
        path.write_text(text)
    return {p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in generated}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('rtl',type=Path)
    for name,sha in apply(parser.parse_args().rtl).items():
        print(sha,name)
