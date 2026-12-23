"""Prepare the BAR equivalence simulation without touching mapped inputs."""
from pathlib import Path
import shutil
import sys
import json
from stage import *

out = Path(sys.argv[1]).resolve()
sources = {}
for name in (DMA, 'dma_bar.sv', 'dma_bench.sv', 'pilot_packets.sv', 'lpc7_encode.sv'):
    data = (BASE/name).read_bytes()
    sources[name] = digest(data)
    (out/name).write_bytes(data)
apply(out)
sources['candidate'] = digest((out/DMA).read_bytes())

# Instantiate both complete DMA requesters. The helper counter remains shared.
raw = (BASE/DMA).read_text()
changed = (out/DMA).read_text()
(out/'original.sv').write_text(raw[:raw.index('endmodule')+len('endmodule')].replace(
    'module dma_bench_wide (', 'module original (') + '\n')
lpc = (out/'lpc7_encode.sv').read_text()
(out/'lpc7_encode.sv').write_text(lpc[:lpc.index(');')+2]+'''
    assign camera_ready = 1'b1;
    assign {busy, done, fault, out_valid, out_last, out_data, pilot_valid, pilot_data} = '0;
endmodule
''')

# Independent live-status exercise using the exact decoder expressions. Drive
# arbitrary changing counter values even in the upper 32 bits of generation.
def decoder(text, start, label):
    begin = text.index(start)
    end = text.index('\n    end\n\n    always @(posedge clk) begin',begin)+len('\n    end')
    return 'module '+label+''' (
    input wire clk, input wire [9:0] bar_addr, input wire [223:0] status,
    output reg [31:0] bar_read_data
);
    localparam [2:0] DONE=5;
    wire [2:0] state=status[2:0];
    wire busy=status[3];
    wire [3:0] errors=status[7:4];
    wire [33:0] c2h_words=status[41:8], h2c_words=status[75:42];
    wire [63:0] frame_id=status[139:76], generation=status[203:140];
    wire pilot_failed=status[204],pilot_wait=status[205],pilot_commit=status[206],session_reset=status[207];
''' + text[begin:end] + '\nendmodule\n'

(out/'probe.sv').write_text(decoder(raw, '    always @* begin\n        case (bar_addr)', 'probe_old') +
                            decoder(changed, '    // Capture the one-hot read select', 'probe_new'))
for name in ('compare.sv','test.cpp'):
    shutil.copyfile(HERE/name, out/name)
(out/'sources.json').write_text(json.dumps(sources,indent=2)+'\n')
