"""Extract unedited portions from both requester variants and pair with dma_bar."""
from stage import BASE,DMA,HERE,ROOT,apply,digest,patch
from pathlib import Path
import shutil
import json
EXPECTED='084ebf610f0fa24210d7cada876a2ab5f125fc37070b5757dfa7c3c548a0282b'
out=HERE/'build/sim'
out.mkdir(exist_ok=True,parents=True)
sources={}
for case in 'KH':
    base=ROOT/case/'build/apb/rtl'
    test=HERE/'build'/case/'rtl'
    before={f.name:digest(f.read_bytes()) for f in base.iterdir() if f.is_file()}
    after={f.name:digest(f.read_bytes()) for f in test.iterdir() if f.is_file()}
    if after!={**before,DMA:EXPECTED} or before[DMA]!=BASE or patch(base/DMA)!=(test/DMA).read_text():
        raise ValueError(case)
    names=['dma_bar.sv','result_cdc.sv','stream_cdc.sv']
    for name in names:
        shutil.copyfile(base/name,out/name)
    sources[case]={n:before[n] for n in names+[DMA]}
    sources[case]['candidate']=after[DMA]
if sources['H']!=sources['K']: raise ValueError('different input sets')
(HERE/'sources.json').write_text(json.dumps(sources,indent=2)+'\n')

def extract(rtl,label):
    text=(rtl/DMA).read_text()
    stats=text[text.index('    wire [255:0] ddr_snapshot, stats_out;'):text.index('    lpc7_encode encode (')]
    begin=text.index('    // Predecode the read address') if label=='new' else text.index('    always @* begin\n        case (bar_addr)')
    read=text[begin:text.index('\n    end\n\n    always @(posedge clk) begin',begin)+len('\n    end')]
    return '''`timescale 1ns/1ps
module test_''' + label + ''' (
    input wire clk,axi_clk,rst_n,ddr_reset_n,
    input wire [255:0] snapshot,
    input wire [9:0] bar_addr,
    input wire [63:0] stamp,
    output reg [31:0] bar_read_data,
    output wire [255:0] latched,
    output wire pending,ready
);
    localparam [2:0] DONE=5;
    wire [2:0] state=stamp[2:0];
    wire busy=stamp[3];
    wire [3:0] errors=stamp[7:4];
    wire [33:0] c2h_words=stamp[33:0], h2c_words=stamp[63:30];
    wire [63:0] frame_id=stamp, generation=~stamp;
    wire pilot_failed=stamp[8],pilot_wait=stamp[9],pilot_commit=stamp[10],session_reset=stamp[11];
''' + stats + '''
    assign ddr_snapshot=snapshot;
    assign latched=ddr_latched;
    assign pending=pending_stats;
    assign ready=stats_ready;
''' + read + '''
endmodule
'''
(out/'blocks.sv').write_text(extract(base,'old')+extract(test,'new'))
for name in ('compare.sv','test.cpp'):shutil.copyfile(HERE/name,out/name)
