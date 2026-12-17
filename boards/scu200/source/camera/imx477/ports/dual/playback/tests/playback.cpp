// Standalone AXI responder and independent raster timing checks, no hardware.
#include "Vcam8_playback.h"
#include <cstdint>
#include <iostream>
#include <stdexcept>

namespace {
constexpr unsigned pairs=960, height=1080, words=pairs*height;
constexpr unsigned stride=words*4, bursts=stride/512, period=6250000;
constexpr uint64_t base=0x80000000ULL, limit=base+(1ULL<<30);
constexpr unsigned prime=16384;

void require(bool ok,const char *message){
    if(!ok) throw std::runtime_error(message);
}

uint32_t pattern(unsigned slot,unsigned index){
    const unsigned x=index%pairs,y=index/pairs;
    const uint8_t y0=37*x+11*y+slot, y1=y0+17;
    const uint8_t cb=19*x+23*(y/2)+slot, cr=13*x+17*(y/2)+3*slot;
    return uint32_t(y0) | uint32_t(cb)<<8 | uint32_t(y1)<<16 | uint32_t(cr)<<24;
}

struct Bench {
    Vcam8_playback d;
    uint32_t random=0xe02088de;
    unsigned sent=0,issued=0,accepted=0;
    uint64_t held=0;

    unsigned rnd(){
        random ^= random<<13; random ^= random>>17; random ^= random<<5;
        return random;
    }

    void step(){
        d.clk=1;
        d.eval();
        d.clk=0;
        d.eval();
    }

    void clear(){
        d.start=0; d.word_ready=1; d.reset=1; d.frame_index=0; d.arready=0;
        d.rvalid=0; d.rlast=0; d.rresp=0; d.clk=0; d.eval();
        step();
        d.reset=0; d.eval();
        sent=issued=accepted=0;
        held=0;
        require(d.ready && !d.fault && !d.word_valid && !d.busy && !d.done,"hard reset");
    }

    static unsigned pause_length(unsigned index){
        // Exercise SOF, the two sides of a RAM word boundary, EOL,
        // a mid-raster pause much longer than a FIFO fill and final EOL.
        switch(index){
            case 0: return 20000;
            case 7: return 6001;
            case 8: return 7000;
            case pairs-1: return 5000;
            case words/2+3: return 1000000;
            case words-1: return 95000;
            default: return 0;
        }
    }

    void healthy(unsigned slot,unsigned sequence,bool backpressure=false){
        require(d.ready,"busy at frame boundary");
        bool response=false;
        unsigned latency=0,beat=0;
        const uint64_t origin=uint64_t(sequence-1)*period;
        unsigned next=prime, eof=0, blocked=0, paused=0, directed=0;
        unsigned gap_stalls=0, random_stalls=0, stall_lanes=0;
        sent=issued=accepted=0;
        for(unsigned t=0;t<period;++t){
            d.start=t==0;
            d.frame_index=t ? (slot^0xff) : slot;
            d.arready=(rnd()&3)!=0;
            d.rvalid=response && latency==0 && (rnd()&7)!=0;
            d.rlast=beat==15;
            if(d.rvalid) for(int i=0;i<8;++i) d.rdata[i]=pattern(slot,sent*8+i);
            // Drive ready independently of the DUT. A low ready during
            // horizontal blanking must not freeze the timing accumulator.
            const bool expected=t==next && accepted<words;
            const unsigned pause=backpressure ? pause_length(accepted) : 0;
            d.word_ready=!backpressure || (expected ?
                (pause ? paused==pause : (rnd()&7)!=0) : (rnd()&1)!=0);
            if(!expected && !d.word_ready && t>prime && !eof) ++gap_stalls;
            d.eval();
            require(!d.fault && !d.protocol_fault && !d.underflow,"unexpected playback fault");
            require(d.ready==(!t || (eof && t>eof)) && d.busy!=d.ready,"ready/busy handshake");
            require(d.done==(eof && t==eof+1),"completion pulse");
            require(d.rready==response,"outstanding transaction mismatch");
            if(held) require(d.arvalid && d.araddr==held,"address changed while stalled");
            if(d.arvalid){
                const uint64_t wanted=base+uint64_t(slot)*stride+512ULL*issued;
                require(issued<bursts && !response && d.araddr==wanted,"out-of-order AXI burst");
                require(d.arlen==15 && d.arsize==5 && d.arburst==1,"AXI burst shape");
                require(d.araddr+512<=limit && (d.araddr&4095)<=3584,"page or aperture crossing");
                held=d.arready ? 0 : d.araddr;
                if(d.arready){
                    ++issued; response=true; beat=0;
                    latency=8+rnd()%160;
                }
            }else if(response && latency){
                --latency;
            }else if(d.rvalid){
                require(d.rready,"stalled AXI data");
                ++sent;
                if(++beat==16) response=false;
            }

            require(d.word_valid==expected,"wrong YUYV arrival cycle");
            require(d.word_sof==(expected && !accepted),"SOF");
            require(d.word_eol==(expected && accepted%pairs==pairs-1),"EOL");
            if(t>=prime)
                require(d.word_frame_id==sequence && d.word_capture_ticks==origin+prime,"metadata changed");
            if(expected){
                // Check every offer, including every clock of a long hold.
                require(d.word_data==pattern(slot,accepted),"YUYV data");
                if(!d.word_ready){
                    ++blocked;
                    ++paused;
                    ++next;
                    stall_lanes|=1u<<(accepted%8);
                    if(!pause) ++random_stalls;
                }else{
                    if(pause){
                        require(paused==pause,"incorrect held-word duration");
                        ++directed;
                    }
                    paused=0;
                    ++accepted;
                    next=prime+blocked+((accepted/pairs)*37500+(accepted%pairs)*35)/14;
                    if(accepted==words) eof=t;
                }
            }
            step();
        }
        require(!held && !response && issued==bursts && sent==bursts*16 && accepted==words,"frame dimensions");
        if(backpressure)
            require(directed==6 && stall_lanes==255 && gap_stalls && random_stalls,"missing stall coverage");
        require(eof==prime+blocked+((height-1)*37500+(pairs-1)*35)/14,"final timing");
        std::cout<<"slot="<<slot<<" SOF="<<origin+prime<<" last="<<origin+eof
                 <<" YUYV="<<accepted<<" bursts="<<issued<<" stalled="<<blocked
                 <<" gap_ready_low="<<gap_stalls<<"\n";
    }

    void issue(bool prime_only=false){
        d.start=1; d.eval(); step(); d.start=0;
        d.arready=!prime_only;
        for(unsigned i=0;i<8 && !d.arvalid;++i) step();
        require(d.arvalid,"no offered request");
        step();
        if(!prime_only) require(d.rready,"no committed read");
    }

    void beat(bool last,unsigned resp=0){
        require(d.rready,"response not drained");
        d.rvalid=1; d.rlast=last; d.rresp=resp; d.eval();
        step(); d.rvalid=0; d.rlast=0; d.rresp=0; d.eval();
    }

    void sticky(bool underflow){
        d.start=1;
        for(int i=0;i<20;++i){
            require(d.fault && d.underflow==underflow && d.protocol_fault!=underflow,"fault not sticky");
            require(!d.ready && !d.busy && !d.arvalid && !d.rready && !d.word_valid && !d.done,"fault not quiescent");
            step();
        }
    }

    void faults(){
        // An unaccepted AR must remain stable past the failed prime deadline.
        clear(); issue(true);
        const auto addr=d.araddr;
        for(unsigned t=0;t<prime+4;++t){
            require(d.arvalid && d.araddr==addr && !d.word_valid,"lost held AR");
            step();
        }
        require(d.underflow && d.busy,"missing prime underflow");
        d.arready=1; step();
        for(unsigned b=0;b<16;++b) beat(b==15);
        sticky(true);

        // Saturate the return until 256 beats, then stop halfway through a
        // committed burst. A later bus completion must still be drained.
        clear(); issue();
        for(unsigned b=0;b<264;++b){
            for(int n=0;n<4 && !d.rready;++n) step();
            beat(b%16==15);
        }
        unsigned emitted=0;
        for(unsigned t=0;t<prime+10000 && !d.fault;++t){
            if(d.word_valid && emitted==264*8-1){
                d.word_ready=0;
                d.eval();
                for(int i=0;i<10000;++i){
                    require(!d.fault && d.word_valid && !d.done,"premature starvation during stall");
                    step();
                }
                d.word_ready=1;
                d.eval();
            }
            emitted+=d.word_valid;
            step();
        }
        require(d.underflow && d.busy && emitted==264*8,"wrong mid-frame starvation");
        for(unsigned b=8;b<16;++b) beat(b==15);
        sticky(true);

        clear(); issue(); beat(true); sticky(false); // early RLAST
        clear(); issue();
        for(unsigned b=0;b<16;++b) beat(false);
        require(d.protocol_fault && d.rready,"late RLAST did not drain");
        beat(true); sticky(false);
        clear(); issue();
        for(unsigned b=0;b<16;++b) beat(b==15,b==2 ? 2 : 0);
        sticky(false);
        clear(); d.rvalid=1; step(); d.rvalid=0; sticky(false);
        clear();
    }
};
}

int main(int argc,char **argv){
    Verilated::commandArgs(argc,argv);
    try{
        Bench b;
        b.faults();
        b.healthy(0,1);
        b.healthy(255,2);
        b.healthy(137,3,true);
        b.healthy(0,4); // No reset after final EOL backpressure.
        std::cout<<"CAM8_PLAYBACK_PASS frames=4 fault_cases=6\n";
        return 0;
    }catch(const std::exception& e){
        std::cerr<<"CAM8_PLAYBACK_FAIL "<<e.what()<<"\n";
        return 1;
    }
}
