"""Stage measured H sources, optional Sol cost, Terra horizontal range and passive taps."""
from pathlib import Path
import sys,subprocess,shutil,json,hashlib
from stage import HERE,ROOT,stage,one
mode=sys.argv[1]
if mode not in ('x11','x15','priced','priced11','priced15','mix','mix15','mixcdef','mixfine','mixstrips','mixtwo'):raise ValueError(mode)
out=HERE/'build'/mode
out.mkdir(parents=True,exist_ok=True)
map6=ROOT/'H/build/map6/inputs'
if mode.startswith('mix'):
    map6=ROOT/'next/cad/H/mix/rtl'
    expected=json.loads((map6.parent/'candidate.json').read_text())['expected']
probe=ROOT/'E/ddr/matched/build/shared-H'
files=[Path(f).name for f in (ROOT/'B/sources.f').read_text().splitlines()]
files+=['ingress_pair.sv','aligned_sad.sv','motion_cache.sv','motion_axi.sv','stream_cdc.sv','strip_store.sv','fpv_mv_syntax.sv']
for f in files:
    if mode.startswith('mix'):
        assert hashlib.sha256((map6/f).read_bytes()).hexdigest()==expected['inputs/'+f],f
    else:assert (map6/f).read_bytes()==(probe/'rtl'/f).read_bytes(),f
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
if mode.startswith('priced'):
    subprocess.run([sys.executable,'-B',ROOT/'next/sol/stage.py',out],check=True)
if mode not in ('priced','mix','mixcdef','mixfine','mixstrips','mixtwo'):stage(out,int(mode[-2:]))
src=(ROOT/'duel/terra/fast/driver.cpp').read_text()
src=one(src,'moved=0,','moved=0, far=0,')
src=one(src,'moved+=d.selected!=0;','moved+=d.selected!=0;far+=d.selected>=9;')
src=one(src,'for(int k=0;k<16;++k)fprintf', 'fprintf(stderr," far %u",far);\n    for(int k=0;k<16;++k)fprintf')
if mode=='mixtwo':
    import two
    two.stage(out)
    src=src.replace(' far %u',' strips %u')
if mode=='mixstrips':
    import packed
    packed.stage(out)
    src=src.replace(' far %u',' strips %u')
if mode=='mixfine':
    import fine
    fine.stage(out)
    src=src.replace(' far %u',' fine %u')
if mode=='mixcdef':
    from directional import adapt
    src=adapt(out,src)
(out/'driver.cpp').write_text(src)
