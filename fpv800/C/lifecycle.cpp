// Directed frame-lifetime regression. Never opens a device.
#include "Vlifecycle.h"
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <vector>
using Words=std::vector<uint64_t>;
static Vlifecycle d;
static void require(bool ok,const char *why) {
    if (!ok) {fprintf(stderr,"FAIL %s\n",why); exit(1);}
}
static void tick() {
    d.clk=0; d.eval();
    require(!d.same_bank,"simultaneous physical read and write");
    d.clk=1; d.eval();
}
static void reset_session() {
    d.frame_valid=0; d.host_valid=0; d.host_last=0; d.out_ready=0;
    d.reset=1; d.fault=0; tick(); tick();
    d.reset=0; tick();
    require(d.frame_ready && !d.error && !d.out_valid,"session reset");
}
static void begin_frame(bool large,bool key) {
    d.frame_id=uint64_t(key)<<61 | uint64_t(large)<<56 | (key ? 0x9000u : 0x9001u);
    d.frame_valid=1;
    require(d.frame_ready,"frame refused in idle");
    tick(); d.frame_valid=0;
}
static void reject_inter(bool large) {
    begin_frame(large,false);
    for(int i=0;i<16;i++) {
        tick();
        require(d.error && !d.frame_ready && !d.host_ready && !d.out_valid &&
                !d.put && !d.take,"inter accepted without valid reference");
    }
}
enum Break {None,Abort,Clear,BeforeFooter};
static Words run(bool large,bool key,Break stop=None) {
    begin_frame(large,key);
    const int blocks=large?1792:960;
    int input=0,reads=0,writes=0,holds=0;
    Words out;
    bool stall=false,stalled_last=false;
    uint64_t pending=0;
    for(int t=0;t<4000000;t++) {
        bool data=input<96*blocks;
        d.host_valid=input<783360;
        d.host_last=input==783359;
        d.host_data=0x80808080u;
        if(data && input%96<64) {
            // Nontrivial data on both sides of a partial update.
            unsigned v=64+((input/96+input/4+3*int(key))&127);
            if(stop==Abort || stop==Clear) v=255-v;
            d.host_data=v*0x01010101u;
        }
        d.out_ready=(t%13)>5;
        d.clk=0; d.eval();
        if(stop==BeforeFooter && d.out_last) {d.out_ready=0; d.eval();}
        require(!d.error && !d.frame_ready,"unexpected fault or next-frame credit");
        if(stall)require(d.out_valid && d.out_data==pending && d.out_last==stalled_last,
                         "changed output during backpressure");
        if(d.host_valid && d.host_ready) ++input;
        if(d.take) ++reads;
        if(d.put) ++writes;
        if(!key) require(reads>=writes,"unread block overwritten");
        stall=d.out_valid && !d.out_ready;
        if(stall){pending=d.out_data; stalled_last=d.out_last; ++holds;}
        bool end=d.out_last && d.out_ready;
        if(d.out_valid && d.out_ready) out.push_back(d.out_data);
        tick();
        if((stop==Abort || stop==Clear) && writes==17*23+8) {
            require(input<96*blocks && out.empty(),"incorrect partial interruption");
            if(stop==Abort) {
                d.fault=1; tick(); d.fault=0;
                d.frame_valid=1;
                for(int i=0;i<8;i++) {
                    tick(); require(d.error && !d.frame_ready && !d.host_ready && !d.out_valid,
                                    "fault did not invalidate session");
                }
            }
            reset_session(); reject_inter(large);
            return out;
        }
        if(stop==BeforeFooter && stall && stalled_last) {
            require(writes==blocks*17,"aborted before memory drain");
            for(int j=0;j<32;j++) {
                tick(); require(d.out_last && d.out_data==pending && !d.frame_ready,"premature commit");
            }
            reset_session(); reject_inter(large);
            return out;
        }
        if(end) {
            require(input==783360 && writes==blocks*17 && reads==(key ? 0:blocks*17),
                    "wrong end-of-frame counts");
            require(holds>0 && d.frame_ready && out.size()>4,"missing output or stalls");
            require(out[out.size()-2]==d.frame_id && (out.back()>>32)==0x43383030,"wrong footer");
            return out;
        }
    }
    require(false,"timeout"); return out;
}
int main(){
    for (bool large:{false,true}) {
        reset_session();
        Words key=run(large,true),inter=run(large,false);
        reject_inter(!large);
        for(auto stop:{Abort,Clear,BeforeFooter}) {
            reset_session();
            require(run(large,true)==key,"failed warm restart");
            run(large,false,stop);
            reset_session();
            require(run(large,true)==key,"changed key after recovery");
            require(run(large,false)==inter,"changed inter after recovery");
            printf("PASS %dp interruption=%d restart key+inter identical\n",large?480:360,int(stop));
            fflush(stdout);
        }
    }
    d.final();
}
