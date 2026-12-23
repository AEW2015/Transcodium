"""Generate the stock-size LPC7 session adapter for B."""
from pathlib import Path
import shutil
import stage
here=stage.here
base=here.parents[1]
dest=here/'build/staged'
rtl=dest/'rtl'
for tree in ('rtl','fpga'):
    shutil.copytree(base/tree,dest/tree,dirs_exist_ok=True)
for f in ('gen/last_worker.sv','gen/last_stream.sv','fpv_last.sv'):
    shutil.copy(here/f,rtl)
p=rtl/'rtl.f'
keep=['ingress_pair','strip_store','stream_cdc','result_cdc','lpc7_encode',
      'pilot_cdc','pilot_packets','pilot_spool']
p.write_text(''.join(x+'.sv\n' for x in keep)+''.join(Path(x).name+'\n' for x in (here/'sources.f').read_text().splitlines()))
p=rtl/'strip_store.sv'
p.write_text(p.read_text().replace('input logic clk, reset,','input logic clk, reset, input logic [12:0] blocks,').replace('filled == 8160','filled == blocks'))
p=rtl/'dma_bench_wide.sv'
p.write_text(p.read_text().replace('!write_large;', '!write_large && !pilot_meta && !split;'))
lines=[]
for k,fps in enumerate([30,24,20,15]):
    for i,(w,h) in enumerate([(640,360),(854,480),(960,540),(1280,720),(1920,1080)]):
        x,y=(w-1)//64,(h-1)//64
        n=(x+1)*(y+1)*16
        budget=100000//fps-64
        step=((budget-135)*4096+n//2)//n
        lines.append(f"                    5'd{8*k+i}: begin sb_x_last<=5'd{x}; sb_y_last<=5'd{y}; blocks<=13'd{n}; budget<=16'd{budget}; step_q12<=16'd{step}; end")
p=rtl/'ingress_pair.sv'
p.write_text(p.read_text().split("    localparam logic [1:0] HOST")[0]+(here/'ingress.svh').read_text().replace('                    // CONFIG_TABLE','\n'.join(lines)))
s=(base/'tests/quad_sim.cpp').read_text()
s=s.replace('0x34567890','uint32_t(strtoul(getenv("FPV_B_HI"),nullptr,0))')
s=s[:s.index('        unsigned end = result')] + s[s.index('        ofstream output'):]
s=s.replace('    void run() {', '''    void run(bool first_run) {
        unsigned base=ticks;
        reads=writes=returned=left=fence=reordered=stalls=0;
        got_fence=false;
        result.clear();
        pending.fill(-1);
        if (first_run) {''')
s=s.replace('        put(12,', '        }\n        put(12,')
s=s.replace('ticks, reordered, stalls);','ticks-base, reordered, stalls);')
s=s.replace('if (argc != 3)', 'if (argc < 3 || argc%2 != 1)')
s=s.replace('    b.run();\n    b.save(argv[2]);', '''    for (int i=1; i<argc; i+=2) {
        if(i>1) b.input=read_frame(argv[i]);
        b.run(i==1);
        b.save(argv[i+1]);
    }''')
s=s.replace('60000000','300000000')
(dest/'board_test.cpp').write_text(s)
p=dest/'fpga/route.sh'
p.write_text(p.read_text().replace('-endpoints 30','-dump_uncovered -dump_cdc -endpoints 100000').replace('-rpt routed.twr routed.udb','-rpt routed.twr routed.udb 2>&1 | tee "$out/timing.log"'))
s=p.read_text()
s=s.replace('python3 "$here/check_timing.py" "$out"', 'python3 -B "$here/../../../../review/audit.py" "$out" --map "$src" --before-drc')
s=s.replace('echo "Generated $out/routed.bit"', 'python3 -B "$here/../../../../review/audit.py" "$out" --map "$src"\necho "Generated $out/routed.bit"')
p.write_text(s)
