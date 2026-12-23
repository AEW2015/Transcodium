#pragma once
// An independent, deterministic, open-row LPDDR5 timing scheduler.
// Parameter source: gem5 LPDDR5_6400_1x16_BG_BL16. See upstream/lpddr5.py
// for the full original copyright and license. No gem5 runtime dependency.
#include <algorithm>
#include <array>
#include <cstdint>
#include <stdexcept>
namespace lp5 {
using tick = std::uint64_t;
struct Stats {
    tick reads=0,writes=0,hits=0,misses=0,conflicts=0,acts=0,pres=0;
    tick refs=0,ref_blocks=0,max_ticks=0;
};
class Timing {
public:
    // Internal times in 800 MHz command clocks. Round each minimum up.
    static constexpr tick CK_PS=1250, AXI_PS=12000;
    static constexpr tick CL=17, WL=17, BURST=2, CCD_L=4, RCD=15, RP=15;
    static constexpr tick RAS=34, WR=28, RTP=4, WTR=5, WTR_L=10, RTW=1;
    static constexpr tick RRD=4, FAW=16, PPD=2, REFI=3120, RFC=168;
    Stats stats;
    // Optional low-level audit sink, with time in command clocks.
    using Hook = void (*)(tick, const char*, unsigned, unsigned);
    Hook hook=nullptr;
private:
    struct Bank {
        bool valid=false;
        std::uint32_t row=0;
        tick earliest_pre=0;
    };
    std::array<Bank,16> banks{};
    std::array<tick,4> rd{},wr{};
    std::array<tick,4> faw{};
    unsigned faw_index=0;
    tick next_refresh=REFI, ca=0, next_pre=0, next_act=0, last_submit=0;
    static constexpr tick to_ck(tick axi) {return (axi*AXI_PS+CK_PS-1)/CK_PS;}
    static constexpr tick to_axi(tick ck) {return (ck*CK_PS+AXI_PS-1)/AXI_PS;}
    void event(tick t,const char* op,unsigned bank=16,unsigned row=0) {
        if(hook) hook(t,op,bank,row);
    }
    void refresh() {
        // A PREA is reserved before the periodic all-bank refresh. Beat
        // admission always leaves tRP and any recovery time before tREFI.
        bool active=false;
        for(auto &b : banks) {
            if(b.valid) {
                if(b.earliest_pre+RP>next_refresh)
                    throw std::logic_error("LPDDR5 refresh recovery");
                active=true;
                b.valid=false;
            }
        }
        if(active) {
            if(std::max(ca,next_pre)+RP>next_refresh)
                throw std::logic_error("LPDDR5 precharge deadline");
            event(next_refresh-RP,"PREA");
            ++stats.pres;
        }
        event(next_refresh,"REF");
        ca=next_refresh+RFC;
        ++stats.refs;
        next_refresh+=REFI;
    }
    void advance(tick when) {
        while(when>=next_refresh) refresh();
    }
    tick schedule(tick arrival,std::uint32_t address,bool write) {
        // 32-byte BL16, 64 columns per 2 KiB row. Four groups of four
        // banks, successive pages rotate groups. Top 15 bits select row.
        const unsigned bank=(address>>11)&15, group=bank&3, row=address>>15;
        for(;;) {
            auto &b=banks[bank];
            const bool hit=b.valid && b.row==row;
            const bool conflict=b.valid && !hit;
            tick t=std::max(arrival,ca), pre=0, act=0;
            if(conflict) {
                pre=std::max({t,b.earliest_pre,next_pre});
                t=pre+RP;
            }
            if(!hit) {
                // ACT1 and ACT2 occupy consecutive command cycles.
                act=std::max({t,next_act,faw[faw_index]});
                t=act+1+RCD;
            }
            const tick col=std::max(t,write?wr[group]:rd[group]);
            const tick done=col+(write?WL:CL)+BURST;
            const tick recovery=write?done+WR:col+RTP;
            const tick pre_ok=std::max(hit?b.earliest_pre:act+1+RAS,recovery);
            // Conservatively drain the data bus before PREA, even for RD.
            if(std::max(pre_ok,done)+RP>next_refresh) {
                ++stats.ref_blocks;
                refresh();
                continue;
            }
            if(hit) ++stats.hits;
            else {
                if(conflict) {
                    event(pre,"PRE",bank,b.row);
                    ++stats.conflicts;
                    ++stats.pres;
                    next_pre=pre+PPD;
                } else ++stats.misses;
                ++stats.acts;
                event(act,"ACT1",bank,row);
                event(act+1,"ACT2",bank,row);
                b.valid=true;
                b.row=row;
                next_act=act+RRD;
                faw[faw_index]=act+FAW;
                faw_index=(faw_index+1)&3;
            }
            event(col,write?"WR":"RD",bank,row);
            b.earliest_pre=pre_ok;
            ca=col+1;
            if(write) ++stats.writes; else ++stats.reads;
            for(unsigned g=0;g<4;++g) {
                const tick gap=(g==group)?CCD_L:BURST;
                const tick wtr=(g==group)?WTR_L:WTR;
                rd[g]=std::max(rd[g],col+gap+(write?WL+wtr:0));
                wr[g]=std::max(wr[g],col+gap+(write?0:RTW));
            }
            return done;
        }
    }
public:
    // AXI VALID already asserted must remain held until READY, even if
    // this predicate becomes true. Use it only to inhibit new launches.
    bool refreshing(tick now) {
        advance(to_ck(now));
        const tick phase=now%325;
        return now>=325 && phase<18;
    }
    // Reserve a complete AXI burst atomically in FCFS order. Caller passes
    // a byte address and AXI LEN+1. Result is an absolute 12 ns tick.
    tick submit(tick now,std::uint32_t byte_addr,std::uint32_t words,bool write) {
        if(now<last_submit || words==0 || words>64 || (byte_addr&31) ||
           byte_addr>=0x40000000U || (byte_addr&4095)+32*words>4096)
            throw std::invalid_argument("LPDDR5 request order, size or alignment");
        last_submit=now;
        tick arrival=to_ck(now),end=0;
        advance(arrival);
        for(unsigned i=0;i<words;++i)
            end=schedule(arrival,byte_addr+32*i,write);
        const tick ready=to_axi(end);
        stats.max_ticks=std::max(stats.max_ticks,ready-now);
        return ready;
    }
};
}
