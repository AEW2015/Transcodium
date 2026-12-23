// Simulation only. AV1 CDEF, one fixed luma preset, 8-bit, 4:2:0, 64x64 SB.
// The previous unfiltered frame survives all LPDDR4 checks. This testbench
// substitutes its filtered counterpart only at the verified stripe input.
// No future source pixels or outputs from an external decoder are consulted.
#pragma once
#include <cstdint>
#include <utility>
namespace directional {
using namespace dram_sim;
constexpr int W=896,H=512,Blocks=W*H/256;
static Picture previous,filtered;
static int preset=0; // AV1 primary*4 + secondary code, zero is identity
static int unpack_x(int b){return ((b/16)%14)*4+(b&1)+((b>>1)&2);}
static int unpack_y(int b){return ((b/16)/14)*4+((b>>1)&1)+((b>>2)&2);}
static int ilog(int n){return n>0?31-__builtin_clz(unsigned(n)):0;}
struct Line {int s=0,k=0; void add(int v){s+=v;++k;}};
static pair<int,int> direction(const int *src){
    // Project the 64 pixels onto each direction. Scale the energy of each
    // projected line by its reciprocal length. Ties go to the lower index.
    Line lines[8][15]{};
    for(int y=0;y<8;y++)for(int x=0;x<8;x++){
        int label[8]={x+y, y+x/2, y, 3+y-x/2, 7+y-x, 3+x-y/2, x, x+y/2};
        for(int i=0;i<8;i++)lines[i][label[i]].add(src[y*W+x]-128);
    }
    int cost[8]{},d=0;
    for(int i=0;i<8;i++){
        for(auto a:lines[i])if(a.k)cost[i]+=a.s*a.s*(840/a.k);
        if(cost[i]>cost[d])d=i;
    }
    return {d,(cost[d]-cost[d^4])>>10};
}
static int limit(int diff,int strength,int damping){
    const int delta=abs(diff);
    int remain=strength-(delta>>max(0,damping-ilog(strength)));
    int change=clamp(remain,0,delta);
    return diff<0?-change:change;
}
static int filter_pixel(const int* frame,int y,int x,int dir,int pri,int sec,int damping){
    constexpr int dx[8][2]={{1,2},{1,2},{1,2},{1,2},{1,2},{0,1},{0,0},{0,-1}};
    constexpr int dy[8][2]={{-1,-2},{0,-1},{0,0},{0,1},{1,2},{1,2},{1,2},{1,2}};
    int val=frame[y*W+x],lo=val,hi=val,change=0;
    for(int a:{0,2,6}){
        int d=(dir+a)&7,strength=a?sec:pri;
        if(!strength)continue;
        for(int b=0;b<2;b++)for(int sign:{-1,1}){
            int i=y+dy[d][b]*sign,j=x+dx[d][b]*sign;
            if(i<0||i>=H||j<0||j>=W)continue;
            int v=frame[i*W+j];
            hi=max(hi,v);lo=min(lo,v);
            int weight=a?(2-b):(pri&1)?3:(4-2*b);
            change+=weight*limit(v-val,strength,damping);
        }
    }
    int out=val+((change+8-(change<0))>>4);
    return pri&&sec?clamp(out,lo,hi):out;
}
static U prepare(const Picture &next,const vector<bool>&skip){
    require(next.size()==17*Blocks&&skip.size()==Blocks,"bad CDEF shape");
    previous=next;filtered=next;
    vector<int> frame(W*H);
    for(int b=0;b<Blocks;b++){
        int X=unpack_x(b)*16,Y=unpack_y(b)*16;
        for(int x=0;x<16;x++)for(int y=0;y<16;y++)
            frame[(Y+y)*W+X+x]=reinterpret_cast<const uint8_t*>(&next[b*17+x])[y];
    }
    U changed=0;
    for(int b=0;b<Blocks;b++)if(!skip[b]){
        int X=unpack_x(b)*16,Y=unpack_y(b)*16;
        int strength=preset>>2,sec=preset&3;
        if(sec==3)sec=4;
        for(int j:{0,8})for(int i:{0,8}){
            auto dir=direction(&frame[(Y+j)*W+X+i]);int v=dir.second;
            int pri=v?(strength*(4+min(12,ilog(v>>6)))+8)>>4:0;
            for(int yy=0;yy<8;yy++)for(int xx=0;xx<8;xx++){
                int x=i+xx,y=j+yy;
                int out=filter_pixel(frame.data(),Y+y,X+x,strength?dir.first:0,pri,sec,5);
                changed+=(out!=frame[(Y+y)*W+X+x]);
                reinterpret_cast<uint8_t*>(&filtered[b*17+x])[y]=uint8_t(out);
            }
        }
    }
    return changed;
}
}
