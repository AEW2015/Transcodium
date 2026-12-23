"""Rebuild a minimal H test shell around map6 sources, with passive taps."""
from pathlib import Path
import shutil
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
out=HERE/'build'
out.mkdir(exist_ok=True)
map6=ROOT/'H/build/map6/inputs'
probe=ROOT/'E/ddr/matched/build/shared-H'
files=[Path(f).name for f in (ROOT/'B/sources.f').read_text().splitlines()]
files+=['ingress_pair.sv','aligned_sad.sv','motion_cache.sv','motion_axi.sv','stream_cdc.sv','strip_store.sv','fpv_mv_syntax.sv']
for f in files:
    assert (map6/f).read_bytes()==(probe/'rtl'/f).read_bytes(),f
    shutil.copy(map6/f,out/f)
(out/'files.f').write_text('\n'.join(files)+'\n')
shutil.copy(probe/'verify/port.hpp',out)
original=(map6/'ingress_pair.sv').read_text()
ports=original[original.index('    input wire axi_clk,'):].split('\n);',1)[0]
assert ports.count('output logic error')==1
observed={
    1:'committed_valid committed_bank latency_valid latency_verify commit_done wr_valid wr_ready rd_valid rd_ready',
    4:'selected rate_hint',
    8:'error_code',
    7:'max_prefetch max_gather',
    32:'generation prior_beats verify_beats write_beats prior_bursts verify_bursts write_bursts write_replies read_wait write_wait max_first_latency fifo_hold fifo_empty first_latency starvation write_stalls drain_wait',
    128:'wr_data'
}
text='`timescale 1ns/1ps\nmodule fast(\n'
for width,names in observed.items():text+=f'    output wire [{width-1}:0] '+', '.join(names.split())+',\n'
text+='    output wire dispatch,\n'+ports+'\n);\n    ingress_pair dut (.*);\n'
for names in observed.values():
    for name in names.split():text+=f'    assign {name}=dut.{name};\n'
text+='    assign dispatch=dut.start && dut.plane==0;\nendmodule\n'
(out/'fast.sv').write_text(text)
