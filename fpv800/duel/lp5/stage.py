"""Attach the timing model to an isolated copy of the existing H simulation."""
from pathlib import Path
import hashlib, json, shutil, subprocess
here=Path(__file__).resolve().parent
root=here.parents[1]
impl=root/'E/ddr/matched/build/shared-H'
build=here/'build'
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def sub(s,a,b):
    if s.count(a)!=1: raise ValueError(a)
    return s.replace(a,b)

def stage():
    for dst,name in [('rtl','sources'),('.','monitor')]:
        subprocess.run(['sha256sum','--check','--quiet',impl/(name+'.sha256')],cwd=impl/dst,check=True)
    for tree in ('rtl','verify'):
        shutil.copytree(impl/tree,build/tree,dirs_exist_ok=True)
    verify=build/'verify'
    shutil.copyfile(here/'lp5.hpp',verify/'lp5.hpp')
    p=verify/'port.hpp'
    s=p.read_text()
    s=sub(s,'#include <algorithm>','#include <algorithm>\n#include "lp5.hpp"')
    s=sub(s,'    Model &d;', '''    Model &d;
    lp5::Timing timing;
    uint64_t w_done=0, r_done=0;
    void log_request(unsigned a,unsigned len,const char* op,uint64_t done) {
        static const char* path=std::getenv("LP5_TRACE");
        if(!path) return;
        static FILE* f=std::fopen(path,"w");
        require(f!=nullptr,"trace open failed");
        if(!std::ftell(f)) std::fputs("submit_tick,kind,addr,beats,ready_tick,latency_ticks\\n",f);
        std::fprintf(f,"%u,%s,0x%08x,%u,%llu,%llu\\n",clock,op,a,len,
                     (unsigned long long)done,(unsigned long long)(done-clock));
    }''')
    s=sub(s,'        first.clear(); read_samples.clear();','''        first.clear(); read_samples.clear();
        timing.stats={};
        w_done=r_done=0;''')
    s=sub(s,'bool pause=clock%529<13;', 'bool pause=timing.refreshing(clock);')
    s=sub(s,'''        // Withhold AW through WLAST on burst zero. Subsequent bursts offer
        // independent W, AW and AR stalls. Gaps include a synthetic blackout.''','''        // Withhold the first AW until WLAST to preserve the original
        // handshake assertion. Register acceptance of AR and first W.''')
    s=sub(s,'(aw>0 || (total && nw==span(0))) && rng()%8>=2;', '(aw>0 || (total && nw==span(0)));')
    s=sub(s,'inject!=W_TIMEOUT && rng()%8>=2;', 'inject!=W_TIMEOUT && (nw>0 || prev_w);')
    s=sub(s,'inject!=AR_TIMEOUT && rng()%8>=2;', 'inject!=AR_TIMEOUT && prev_ar;')
    s=sub(s,'''        if(pending_b && bdelay) --bdelay;
        if(reading && rdelay) --rdelay;
''','')
    s=sub(s,'pending_b && !bdelay','pending_b && clock>=w_done')
    s=sub(s,'reading && !rdelay && !pause && inject!=R_TIMEOUT && rng()%8>=2','reading && clock>=r_done && !pause && inject!=R_TIMEOUT')
    s=sub(s,'pending_b=true; bdelay=2+rng()%19;', '''pending_b=true;
            w_done=timing.submit(clock,addr,wlen,true);
            log_request(addr,wlen,"write",w_done);''')
    s=sub(s,'reading=true; nr=0; rdelay=5+rng()%26;', '''reading=true; nr=0;
            r_done=timing.submit(clock,araddr,rlen,false);
            log_request(araddr,rlen,verify?"verify":"prior",r_done);''')
    s=sub(s,'    void finish() {','''    void finish() {
        const auto& stats=timing.stats;
        require(stats.reads==check+prior && stats.writes==layer && stats.acts==stats.misses+stats.conflicts &&
            stats.hits+stats.acts==stats.reads+stats.writes && stats.refs>0,"LPDDR5 command accounting");''')
    p.write_text(s)
    p=verify/'requester.cpp'
    s=p.read_text()
    fields=['reads','writes','hits','misses','conflicts','acts','pres','refs','ref_blocks','max_ticks']
    s=sub(s,'refresh_pause %u\\n','refresh_pause %u'+''.join(' lp5_'+k+' %llu' for k in fields)+'\\n')
    s=sub(s,'d.max_gather,dram.refresh);','d.max_gather,dram.refresh,\n            '+',\n            '.join('(unsigned long long)dram.timing.stats.'+k for k in fields)+');')
    p.write_text(s)
    manifest=dict(parent='E/ddr/matched/build/shared-H',timing_source='https://github.com/gem5/gem5/blob/stable/src/python/gem5/components/memory/dram_interfaces/lpddr5.py',
        source_sha256=digest(here/'upstream/lpddr5.py'),profile='LPDDR5_6400_1x16_BG_BL16',
        parent_manifest_sha256={n:digest(impl/n) for n in ['sources.sha256','monitor.sha256']},
        rtl={n:h for h,n in map(str.split,(impl/'sources.sha256').read_text().splitlines())},
        original_probe={n:digest(impl/'verify'/n) for n in ['probe.sv','port.hpp','requester.cpp']},
        generated_probe={n:digest(verify/n) for n in ['probe.sv','port.hpp','requester.cpp','lp5.hpp']},
        lp5_sources={n:digest(here/n) for n in ['lp5.hpp','stage.py','build.sh']})
    (here/'sources.json').write_text(json.dumps(manifest,indent=2)+'\n')
if __name__=='__main__': stage()
