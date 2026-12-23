// Causal native-luma conditioner. Only a grid of input probes persists.
#include <algorithm>
#include <cstring>
#include <cstdint>
#include <cstdlib>
namespace {
constexpr int W=854,H=480;
int reflect(int i,int n) { return i<0 ? -i : i>=n ? 2*n-2-i : i; }
template<int R> void run(const uint8_t* in,uint8_t* out,int code,int base,uint8_t* prev,bool start) {
    constexpr int D=2*R+1,N=D*D;
    alignas(64) uint16_t pad[W+64]={};
    uint16_t *columns=pad+32;
    alignas(64) int gain[864];
    for(int k=-R;k<=R;k++) {
        const auto* row=in+reflect(k,H)*W;
        for(int x=0;x<W;x++)columns[x]+=row[x];
    }
    for(int y=0;y<H;y++) {
        auto row=in+y*W;
        if(!(y&7))for(int x=0;x<W;x+=8) {
            int cx=std::min(x+4,W-4),cy=std::min(y+4,H-4);
            const uint8_t *p=in+cy*W+cx;
            int gx=std::abs(p[-3]-p[3]),gy=std::abs(p[-3*W]-p[3*W]);
            int contrast=std::max(gx,gy);
            int avg=(p[-3]+p[3]+p[-3*W]+p[3*W]+4*p[0]+4)>>3;
            int idx=(y/8)*107+x/8;
            int diff=start?0:std::abs(avg-int(prev[idx]));
            prev[idx]=avg;
            int boost=base;
            if(code=='m') {
                // Reduce gain through fast changes, most in low-contrast patches.
                boost-=std::min(7,std::max(0,diff-contrast/2-5)/4);
            } else if(code=='e') {
                boost+=std::clamp((contrast-17)/4,-4,4);
            } else if(code=='w') {
                boost+=std::clamp((contrast-9)/5,-1,3);
            }
            for(int i=0;i<8;i++)gain[x+i]=boost;
        }
        if(y) {
            auto hi=in+reflect(y+R,H)*W,lo=in+reflect(y-R-1,H)*W;
            for(int x=0;x<W;x++)columns[x]+=int(hi[x])-int(lo[x]);
        }
        for(int x=1;x<=R;x++){columns[-x]=columns[x];columns[W-1+x]=columns[W-1-x];}
        for(int x=0;x<W;x++) {
            uint16_t sum=N/2;
            for(int k=-R;k<=R;k++)sum+=columns[x+k];
            int g=gain[x],cap=2*g;
            int detail=((int(row[x])-sum/N)*g+8)>>4;
            out[y*W+x]=std::clamp(int(row[x])+std::clamp(detail,-cap,cap),16,235);
        }
    }
    std::memcpy(out+W*H,in+W*H,W*H/2);
}
}
extern "C" void adjust(const uint8_t* in,uint8_t* out,int code,int base,uint8_t* prev,int start){
    if(code=='w')run<4>(in,out,code,base,prev,start);
    else run<3>(in,out,code,base,prev,start);
}
