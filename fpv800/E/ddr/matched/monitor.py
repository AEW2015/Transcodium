"""Extend E's passive requester probe with an independent AXI responder and checks."""
from stage import HERE, E, F, O, sub
import importlib.util
spec=importlib.util.spec_from_file_location('adapter', E/'adapter/stage.py')
adapter=importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter)
ports=adapter.ports
f=O/'F'


BUILD=HERE/'build'
gen=BUILD/'verify'
gen.mkdir(exist_ok=True)
rtl=BUILD/'rtl'
probe=(f/'verify/probe.sv').read_text()
bench=(f/'verify/requester.cpp').read_text()
io,_=ports((rtl/'motion_axi.sv').read_text())
signals={
    1:'committed_valid committed_bank latency_valid latency_verify commit_done',
    8:'error_code',
    7:'max_prefetch max_gather',
    32:'generation prior_beats verify_beats write_beats prior_bursts verify_bursts write_bursts write_replies read_wait write_wait max_first_latency fifo_hold fifo_empty first_latency starvation write_stalls drain_wait',
}
wires=''; taps=''
for n,fields in signals.items():
    for name in fields.split():
        wires+=f'    output wire [{n-1}:0] {name},\n'
        taps+=f'    assign {name} = dut.encode.encoders.{name};\n'
probe=sub(probe,'module probe (\n','module probe (\n'+io+wires)
probe=sub(probe,'    dma_bench_wide dut (.*);','    dma_bench_wide dut (.*);\n'+taps)
(gen/'probe.sv').write_text(probe)
bench=sub(bench,'#include "verilated.h"','#include "verilated.h"\n#include "port.hpp"')
bench=sub(bench,'    Vprobe d;', '''    Vprobe d;
    dram_sim::Port<Vprobe> dram{d};
    unsigned start_generation=0,acks=0;
    bool corrupt=false;''')
bench=sub(bench,'        if (!watching) return;', '''        if (!watching) return;
        if(d.commit_done) {
            if(++acks != 1 || d.generation!=start_generation+1 || !d.committed_valid)
                fail("unexpected DDR commit");
        }
        if(d.valid && !d.prefix_active && acks!=1) fail("payload before DDR commit");''')
bench=sub(bench,'        d.clk = 0;', '''        d.clk = 0; d.axi_clk=0;
        d.ddr_reset_n=d.rst_n; d.ddr_trained=d.rst_n;''')
bench=sub(bench,'            fail("status error");', '''            if (acks || d.generation!=start_generation) fail("commit on rejected frame");
            fprintf(stderr,"REJECT error_code=%u generation=%u first_payload=%u writes=%u\\n",
                    d.error_code,d.generation,first_payload,writes);
            fail("status error");''')
bench=sub(bench,'        d.clk = 1;', '''        // 150 MHz equivalent AXI clock, 3 transfers per five 250 MHz ticks.
        // Sample each port before the rising edge. This is RTL scheduling,
        // not a model of controller/PHY latency or clock skew.
        if(ticks%5==0 || ticks%5==2 || ticks%5==4) {
            if(watching) {dram.drive(); d.eval(); dram.pre();}
            d.axi_clk=1;
            d.eval();
            if(watching) dram.post();
        }
        d.clk = 1;''')
bench=sub(bench,'        current.clear();', '''        current.clear();
        acks=0; start_generation=d.generation;
        corrupt=getenv("BAD_READBACK")!=nullptr && !reading;
        dram.begin(d.committed_bank,nullptr,!reading,corrupt?dram_sim::MISMATCH:dram_sim::NORMAL,
                   ((fid>>56)&7)?15232:8160);
        dram.next=&current;''')
bench=sub(bench,'        watching=false;', '''        if(acks!=1 || d.ddr_fault || d.committed_bank==dram.bank) fail("commit missing");
        dram.finish();
        expect(32,d.generation); expect(33,d.prior_beats); expect(34,d.write_beats);
        expect(35,d.verify_beats); expect(36,d.write_replies); expect(37,d.max_first_latency);
        expect(38,d.read_wait); expect(39,d.write_wait);
        auto latency=dram.read_samples;
        std::sort(latency.begin(),latency.end());
        unsigned p99=latency.empty()?0:latency[(99*latency.size()+99)/100-1];
        fprintf(stderr,"AXI %llx generation %u bank %u prior %u written %u verified %u replies %u prior_bursts %u write_bursts %u verify_bursts %u max_latency %u p99_prior %u read_wait %u write_wait %u starvation %u write_stalls %u drain_wait %u max_prefetch %u max_gather %u refresh_pause %u\\n",
            (unsigned long long)fid,d.generation,d.committed_bank,d.prior_beats,d.write_beats,d.verify_beats,
            d.write_replies,d.prior_bursts,d.write_bursts,d.verify_bursts,d.max_first_latency,p99,
            d.read_wait,d.write_wait,d.starvation,d.write_stalls,d.drain_wait,d.max_prefetch,d.max_gather,dram.refresh);
        watching=false;''')
(gen/'requester.cpp').write_text(bench)
(gen/'port.hpp').write_bytes((E/'ddr/motion_port.hpp').read_bytes().replace(b'motion_sim',b'dram_sim'))
