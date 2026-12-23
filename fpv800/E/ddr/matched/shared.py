"""Compile G and H requesters with one 83 1/3 MHz codec + AXI active edge."""
from stage import HERE, BUILD, E, G, O, digest, sub, apply
import json
import shutil
import sys
name=sys.argv[1]
if name not in ('G','H'): raise ValueError(name)
run=BUILD/f'shared-{name}'
rtl=run/'rtl'
shutil.copytree(G,rtl,dirs_exist_ok=True)
if name=='G':
    base=(G/'rtl.f').read_text().split('lpddr4_apb_init_debug.sv')[0]
    (rtl/'rtl.f').write_text(base)
    monitor=E/'adapter/build/verify'
    info={'path':str(rtl),'physical_port':False}
    for n in [*base.splitlines(),'dma_bench_wide.sv','dma_bench.sv','pilot_scaler.sv']:
        if digest(rtl/n)!=digest(E/'adapter/build/rtl'/n): raise ValueError(n)
else:
    info=apply(rtl,sim=True)
    monitor=BUILD/'verify'
(run/'adapter.json').write_text(json.dumps(info,indent=2)+'\n')
dest=run/'verify'
shutil.copytree(monitor,dest,dirs_exist_ok=True)
cpp=(dest/'requester.cpp').read_text()
cpp=sub(cpp,'        d.codec_clk = (ticks % 3) == 1;', '        d.codec_clk = 0;')
cpp=sub(cpp,'''        d.eval();
        if (watching) {''','''        d.eval();
        if(ticks%3==1) {
            if(watching) {dram.drive(); d.eval(); dram.pre();}
            d.codec_clk=1;
            d.axi_clk=1;
            d.eval();
            if(watching) dram.post();
        }
        if (watching) {''')
a=cpp.index('        // 150 MHz equivalent')
b=cpp.index('        d.clk = 1;',a)
cpp=cpp[:a]+cpp[b:]
if name=='H':
    cpp=sub(cpp,'        dram.next=&current;', '''        dram.next=&current;
        if (reading && getenv("BAD_PRIOR"))
            dram.ram[d.committed_bank].at(16)[7]^=0x80000;''')
    cpp=sub(cpp,'memcmp(&d.rd_data[0],previous[17*idx+old_reads%17].data(),16)',
            '(!getenv("BAD_PRIOR") && memcmp(&d.rd_data[0],previous[17*idx+old_reads%17].data(),16))')
    cpp=sub(cpp,'            if (acks || d.generation!=start_generation)', '''            if (getenv("BAD_PRIOR") && d.pair_checks_ok) fail("altered prior pair accepted");
            if (acks || d.generation!=start_generation)''')
    probe=(dest/'probe.sv').read_text()
    probe=sub(probe,'module probe (','module probe (\n    output wire pair_checks_ok,')
    probe=sub(probe,'    assign selected =','    assign pair_checks_ok = dut.encode.encoders.pair_checks_ok;\n    assign selected =')
    (dest/'probe.sv').write_text(probe)
(dest/'requester.cpp').write_text(cpp)
