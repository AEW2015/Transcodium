// Passive instrumentation for the generated E core. All sampled signals
// belong to the unmodified Verilated design on the low half of each cycle.
#include "Vfpv_last___024root.h"
#define CORE(n) (d.rootp->fpv_last__DOT__encoder__DOT__##n)
#define SYN(n) CORE(syntax__DOT__##n)
#define QUEUE(n) CORE(queue__DOT__##n)
struct SkipMonitor {
    FILE *trace;
    int cw, ch;
    std::vector<int> masks, skip;
    int accepted=0, started=0, modes=0, retired=0, consumed=0, stalled=0;
    int classes[8]={}, contexts[3]={}, skips[3]={};
    SkipMonitor(FILE *f,int w,int h):trace(f),cw(w/16),ch(h/16),masks(cw*ch),skip(cw*ch,-1){}
    void require(bool ok,const char *message) {
        if (!ok) throw std::runtime_error(message);
    }
    void tick(Vfpv_last &d) {
        if (CORE(coeff_valid)&&CORE(coeff_ready)) {
            int b=accepted/18, r=accepted%18;
            require(b<cw*ch && QUEUE(in_index)==(r==17 ? 24:r),"packed input index");
            auto *p=reinterpret_cast<const uint8_t*>(&QUEUE(packed_input)[0]);
            if (trace && fwrite(p,1,10,trace)!=10) throw std::runtime_error("trace write");
            for(int k=0;k<10;k++) if(p[k]) masks[b]|=r<16 ? 1 : r==16 ? 2:4;
            ++accepted;
        }
        if(CORE(queued)&&CORE(syntax_ready)) {
            require(started==retired && accepted>=18*(started+1),"read before commit");
            require(CORE(syntax_skip)==(!d.key && !masks[started]),"skip predicate");
            classes[masks[started]]++;
            started++;
        }
        if(SYN(mode_fire) && SYN(state)==4) {
            require(started==modes+1,"missing block at skip mode");
            int x=SYN(x)/16, y=SYN(y)/16, i=y*cw+x;
            require(x<cw && y<ch && skip[i]<0,"duplicate block");
            int a=y?skip[i-cw]:0, l=x?skip[i-1]:0;
            require(a>=0 && l>=0,"uncoded neighbor");
            int ctx=a+l, expected=!d.key && !masks[modes];
            require(SYN(mode_address)==(ctx ? 543+ctx:528),"wrong skip context");
            require(SYN(mode_symbol)==expected,"wrong skip symbol");
            skip[i]=expected;
            contexts[ctx]++;
            skips[ctx]+=expected;
            modes++;
        }
        if(CORE(token_valid)&&CORE(token_ready)) ++consumed;
        if(SYN(mode_valid)&&!SYN(mode_fire)) ++stalled;
        if(CORE(retire)) {
            require(modes==retired+1 && started==modes,"retired out of order");
            bool omit=!d.key && !masks[retired];
            require(consumed==(omit?0:32),"wrong number of rows");
            consumed=0;
            retired++;
        }
    }
    void finish(int frame) {
        require(retired==cw*ch && retired==started && modes==retired && accepted==retired*18,
                "incomplete frame");
        printf("%d,%d,%d",frame,accepted,stalled);
        for(int n:classes) printf(",%d",n);
        for(int n:contexts) printf(",%d",n);
        for(int n:skips) printf(",%d",n);
        printf("\n");
    }
};
