// Real-picture selector oracle. Rows and columns have independent handshake stalls.
#include "Valigned_sad.h"
#include <array>
#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>

constexpr int W=854,H=480,CW=896,CH=512;
static Valigned_sad d;
static std::array<uint8_t,W*H> src;
static std::array<uint8_t,CW*CH> last;
static constexpr int dx[9]={0,-16,16,0,0,-16,16,-16,16};
static constexpr int dy[9]={0,0,0,-16,16,-16,-16,16,16};
using Metrics=std::array<uint32_t,6>;
static uint64_t cycles=0,stress=0,blocks=0,pauses=0;
static int observed_cycles=0;
static void check(bool ok,const char *why) {
    if(!ok){fprintf(stderr,"FAIL block %llu cycle %llu %s\n",
        (unsigned long long)blocks,(unsigned long long)cycles,why); std::exit(1);}
}
static inline void step(){
    d.clk=1; d.eval();
    d.clk=0; d.eval();
    ++cycles;
}
static void reset(){
    d.reset=1; d.start_valid=d.src_valid=d.ref_valid=d.result_ready=0;
    step(); d.reset=0; step();
    check(d.start_ready && !d.result_valid,"reset");
}
static void patch(int x,int y,Metrics& stats,int threshold=1,bool directed=false,int stop=-1) {
    const int cols=std::min(W-x,16);
    const bool stalls=directed || blocks%37==3;
    const uint64_t begin=cycles;
    int mask=0,base=0,winner=0,min_sad=65536;
    for(int c=0;c<9;++c) {
        if(x+dx[c]<0 || x+dx[c]+cols>W || y+dy[c]<0 || y+dy[c]+16>H) continue;
        mask|=1<<c;
        int value=0;
        for(int j=0;j<16;j++)for(int i=0;i<cols;i++)
            value+=std::abs(int(src[(y+j)*W+x+i])-int(last[(y+dy[c]+j)*CW+x+dx[c]+i]));
        if(!c)base=value;
        if(value<min_sad) {min_sad=value;winner=c;}
    }
    const int choice=base-min_sad>=cols*16*threshold? winner:0;
    check(d.start_ready,"start");
    d.start_valid=1; d.visible_cols=cols; d.legal=mask;
    d.min_gain_per_sample=threshold; step(); d.start_valid=0;
    d.legal=0; d.visible_cols=0; d.min_gain_per_sample=255;
    for(int j=0;j<16;j++) {
        check(d.src_ready && !d.result_valid,"source readiness");
        if(stalls && j%3==2){d.src_valid=0; step(); ++pauses;}
        memset(&d.src_row[0],0x9b,16);
        memcpy(&d.src_row[0],src.data()+(y+j)*W+x,cols);
        d.src_valid=1; step();
        if(stop==0 && j==4){ reset(); return; }
    }
    d.src_valid=0;
    for(int c=0;c<9;++c)for(int i=0;i<16;++i) {
        if(stalls && (i+3*c)%7==1) {
            d.ref_valid=0; step(); step(); pauses+=2;
        }
        check(d.ref_ready && !d.result_valid && d.candidate==c && d.column==i,"reference order");
        auto dst=reinterpret_cast<uint8_t*>(&d.ref_column[0]);
        if((mask&(1<<c)) && i<cols) {
            for(int j=0;j<16;j++)dst[j]=last[(y+dy[c]+j)*CW+x+dx[c]+i];
        } else {
            // A masked candidate is deliberately perfect, and unused edge
            // columns differ. Neither is allowed to leak into the winner.
            for(int j=0;j<16;j++)dst[j]=i<cols ? src[(y+j)*W+x+i] : 0;
        }
        d.ref_valid=1; step();
        if(stop==1 && c==4 && i==9){reset();return;}
    }
    d.ref_valid=0;
    if(stop==2){step(); reset();return;}
    int guard=0;
    while(!d.result_valid){check(++guard<=12,"pipeline did not drain");step();}
    if(stop==3){reset();return;}
    for(int j=0;j<=(stalls?7:0);++j) {
        check(!d.start_ready && d.result_valid && d.baseline_sad==base &&
              d.best_sad==min_sad && d.selected==choice &&
              d.selected_sad==(choice? min_sad:base),"SAD, tie or threshold mismatch");
        if(stalls && j<7){step();++pauses;}
    }
    d.result_ready=1; step(); d.result_ready=0;
    check(d.start_ready,"did not retire");
    if(directed) return;
    if(stalls)++stress;
    else {
        if(!observed_cycles)observed_cycles=cycles-begin;
        check(cycles-begin==uint64_t(observed_cycles),"inconsistent latency");
    }
    stats[0]+=base; stats[1]+=min_sad; stats[2]+=choice? min_sad:base;
    stats[3]+=base>min_sad; stats[4]+=choice!=0; stats[5]+=__builtin_popcount(mask);
    ++blocks;
}
int main() {
    reset(); Metrics discard{};
    // Equal costs, max cost 65280, final candidate wins, and interrupted transactions.
    src.fill(255); last.fill(0);
    for(int i=0;i<4;i++)patch(32,32,discard,0,true,i);
    patch(32,32,discard,255,true);
    for(int j=48;j<64;j++)for(int i=48;i<64;i++)last[j*CW+i]=255;
    patch(32,32,discard,255,true);
    for(int j=48;j<64;j++)for(int i=48;i<64;i++)last[j*CW+i]=254;
    patch(32,32,discard,255,true);
    patch(848,464,discard,1,true);
    auto read=[](void *ptr,size_t n){check(fread(ptr,1,n,stdin)==n,"input truncated");};
    uint32_t frames;read(&frames,4);
    check(frames>0 && frames<=464,"invalid picture count");
    const auto start=cycles; pauses=0;
    printf("frame,blocks,base_sad,best_sad,gated_sad,strict_wins,clear_wins,candidates\n");
    for(unsigned f=0;f<frames;f++){
        Metrics expected{},got{};
        read(expected.data(),24);read(src.data(),src.size());read(last.data(),last.size());
        for(int y=0;y<H;y+=16)for(int x=0;x<W;x+=16)patch(x,y,got);
        check(got==expected,"software aggregate mismatch");
        printf("%u,1620",f);for(auto n:got)printf(",%u",n);printf("\n");fflush(stdout);
    }
    check(cycles-start==blocks*observed_cycles+pauses,"unaccounted cycles");
    fprintf(stderr,"PASS frames=%u blocks=%llu stressed=%llu stall_cycles=%llu cycles_per_block=%d aborts=4\n",
        frames,(unsigned long long)blocks,(unsigned long long)stress,(unsigned long long)pauses,observed_cycles);
    d.final();
}
