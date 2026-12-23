// Exercise original and proposed serializers against independent data traces.
// One tick is a half DMA clock. Odd codec periods walk the relative phase.
#include "Vcompare.h"
#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <random>
#include <string>
static Vcompare d;
static unsigned t, sent, accepted, n, period, phase;
static constexpr unsigned COUNT=131072;
static const char *label;
static void check(bool cond, const char *detail) {
    if (!cond) {
        fprintf(stderr,"FAIL %s %s tick=%u sent=%u accepted=%u %s\n",
                d.original?"original":"candidate",label,t,sent,accepted,detail);
        std::exit(1);
    }
}
static bool dma_edge() {return t%2==0;}
static bool codec_edge() {return t%period==phase;}
static void step() {
    d.cam_clk=dma_edge();
    d.codec_clk=(t+period-phase)%period<period/2;
    d.eval();
    ++t;
}
static uint64_t payload(unsigned i) {
    if(n==61804 && i<61440) return 0;
    // Distinct low and high halves, including a nonzero terminal high.
    return uint64_t(0x81aa0000u+17*i)<<32 | (0x21540000u+37*i);
}
static uint32_t expected(unsigned i) {
    if (i<2*n) return uint32_t(payload(i/2)>>(32*(i&1)));
    if (i==COUNT-4) return 0x37525043;
    return i==COUNT-3 ? 8*n : 0;
}
enum Mode {OPEN,STALL,ABORT,CLEAR,RESET,ERROR,OVERSIZE,REJECT};
static unsigned run(const char *name,unsigned words,unsigned p,Mode mode,bool original,unsigned offset) {
    label=name; t=sent=accepted=0; n=words; period=p; phase=offset;
    d.reset_n=0; d.clear=0; d.camera_abort=0; d.camera_begin=0;
    d.original=original;d.ingress_error=0;d.desc_ready=mode!=REJECT;
    d.result_valid=0;d.out_ready=0;d.result_data=0;d.result_last=0;d.eval();
    for(unsigned i=0;i<30;++i) step();
    d.reset_n=1;
    for(unsigned i=0;i<60;++i) step();
    d.camera_begin=1; step(); d.camera_begin=0; step();
    check(mode==REJECT || (d.busy && !d.done && !d.fault),"start failed");
    unsigned pops=0,src_blocked=0,lo_stalls=0,hi_stalls=0,early=0,first=0;
    unsigned force_first=1024,force_last=2048,force_terminal=256;
    bool expected_pop=false,source_held=false,stalled=false,was_last=false,inject=false;
    uint32_t held_data=0;
    std::mt19937 source(4276),sink(8159);
    for(;t<4000000;) {
        if (codec_edge()) {
            d.result_valid=sent<n && (source_held || mode!=STALL || source()%7);
            d.result_last=sent+1==n;
            d.result_data=payload(sent);
        }
        if (dma_edge()) {
            d.out_ready=1;
            if (mode==STALL) {
                d.out_ready=(sink()%7)>2;
                if(accepted==1 && force_first) { --force_first; d.out_ready=0; }
                if(accepted==2*n-1 && force_last) { --force_last; d.out_ready=0; }
                if(accepted==COUNT-1 && force_terminal) { --force_terminal; d.out_ready=0; }
            } else if ((mode==CLEAR || mode==ABORT || mode==RESET || mode==ERROR) && accepted==17) {
                d.out_ready=0;
                if (n!=129 && force_first>900) --force_first;
                else {
                    d.clear=mode==CLEAR; d.camera_abort=mode==ABORT;
                    d.reset_n=mode!=RESET; d.ingress_error=mode==ERROR;
                    inject=true;
                }
            }
        }
        d.eval();
        if(codec_edge()) {
            source_held=d.result_valid && !d.result_ready;
            src_blocked+=source_held;
            if(d.result_valid && d.result_ready) ++sent;
        }
        if(dma_edge()) {
            if(inject && mode!=ERROR) {
                check(!d.out_valid && !d.pop,"stale upper or pop on reset/clear/abort");
                step(); check(!d.busy && !d.done,"reset/clear/abort ignored");break;
            }
            if(d.fault) {
                check(!d.out_valid && !d.done,"fault leaked output");
                check((mode==REJECT && !accepted) || (mode==ERROR && inject) ||
                      (mode==OVERSIZE && accepted==COUNT-4),"unexpected fault");
                break;
            }
            if(d.done) {
                check(accepted==COUNT && sent==n && pops==n,"bad final accounting");
                check(!d.out_valid && !d.busy && !d.pop,"residual activity");
                check(mode==OPEN || mode==STALL,"unexpected completion");
                break;
            }
            if(!original) {
                check(bool(d.pop_ready)==expected_pop,"registered FIFO-ready pulse off by one");
                check(bool(d.pop)==expected_pop,"missing or unsolicited pop");
            }
            if (d.pop) { ++pops; early+=!d.out_ready; }
            if(stalled) check(d.out_valid && d.out_data==held_data && bool(d.out_last)==was_last,"output changed under stall");
            stalled=d.out_valid && !d.out_ready;
            if(stalled) {
                held_data=d.out_data; was_last=d.out_last;
                if(d.high) ++hi_stalls; else ++lo_stalls;
            }
            expected_pop=false;
            if(d.out_valid) {
                check(accepted<COUNT && d.out_data==expected(accepted),"wrong DWORD");
                check(bool(d.out_last)==(accepted==COUNT-1),"wrong terminal flag");
                check(bool(d.padding)==(accepted>=2*n),"early padding");
                if(d.out_ready) {
                    if(!accepted) first=t;
                    expected_pop=accepted<2*n && !(accepted&1);
                    ++accepted;
                }
            }
        }
        step();
    }
    check(t<4000000,"timeout");
    if(mode==STALL) {
        check(lo_stalls && hi_stalls>=3072,"missing backpressure");
        check(original || early>=2,"registered pop not exercised under stall");
        if(n>64) check(src_blocked,"no FIFO full pressure");
    }
    printf("%s,%s,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u\n",name,
           original?"original":"registered",n,p,phase,sent,accepted,pops,src_blocked,lo_stalls,hi_stalls,early,first/2,t/2);
    fflush(stdout);
    return t;
}
int main() {
    puts("case,serializer,words64,codec_period_half_dma,codec_phase_half_dma,source_words,dma_words32,pops,blocked_source_cycles,low_or_pad_stalls,high_stalls,pops_during_stalls,first_dma_cycle,last_dma_cycle");
    struct Case {const char *name;unsigned n,p;Mode mode;unsigned offset=1;};
    const Case cases[]={
        {"one",1,6,OPEN},{"empty_after_low",2,9,STALL},{"native_prefix",61804,6,OPEN},
        {"shared_prefix",61804,6,OPEN,0},{"shared_pressure",61804,6,STALL,0},
        {"synchronous",65534,2,STALL,0},{"native_pressure",61804,6,STALL},{"saturated",65534,2,STALL},
        {"phase_walk",264,5,STALL},{"overflow",65535,6,OVERSIZE},
        {"pending_abort",129,6,ABORT,0},{"pending_clear",129,6,CLEAR,0},{"pending_reset",129,6,RESET,0},
        {"held_abort",241,5,ABORT},{"held_clear",241,6,CLEAR},{"held_reset",241,7,RESET},
        {"held_fault",241,5,ERROR},{"bad_descriptor",17,6,REJECT},{"restart",31,6,OPEN}};
    for(auto c:cases){
        auto a=run(c.name,c.n,c.p,c.mode,true,c.offset);
        auto b=run(c.name,c.n,c.p,c.mode,false,c.offset);
        if(c.mode==OPEN) check(a==b,"unstalled timing changed");
    }
    d.final();
    fprintf(stderr,"PASS original and registered serializer fixtures\n");
}
