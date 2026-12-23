// Native I420 only. A single picture is sufficient. The FPGA owns LAST.
#include <algorithm>
#include <cstdint>
#include <cstring>

namespace {
constexpr int W=854, H=480;
inline int reflect(int t,int size) {
    return t<0 ? -t : t>=size ? 2*size-2-t : t;
}
template<int R> void enhance(const uint8_t* __restrict in, uint8_t* __restrict out, int cap, int amount){
    constexpr int span=2*R+1, area=span*span;
    // Reuse vertical window sums. All sums are exact in 16 bits.
    alignas(64) uint16_t pad[W+64]={};
    uint16_t* col=pad+32;
    for(int k=-R;k<=R;++k){
        const auto* row=in+reflect(k,H)*W;
        for(int x=0;x<W;++x)col[x]+=row[x];
    }
    for(int y=0;y<H;++y){
        const auto *src=in+y*W;
        auto *dst=out+y*W;
        if(y){
            const auto* add=in+reflect(y+R,H)*W;
            const auto* old=in+reflect(y-R-1,H)*W;
            for(int x=0;x<W;++x)
                col[x]+=int(add[x])-old[x];
        }
        for(int i=1;i<=R;++i){
            col[-i]=col[i];
            col[W-1+i]=col[W-1-i];
        }
        for(int x=0;x<W;++x){
            uint16_t sum=area/2;
            for(int i=-R;i<=R;++i)sum+=col[x+i];
            const int mean=sum/area;
            const int pixel=src[x];
            const int detail=amount==16 ? pixel-mean : ((pixel-mean)*amount+8)>>4;
            const int boosted=pixel+std::clamp(detail,-cap,cap);
            dst[x]=std::clamp(boosted,16,235);
        }
    }
    std::memcpy(out+W*H,in+W*H,W*H/2);
}
}
extern "C" int detail(const uint8_t* src,uint8_t* dst,int radius,int cap,int amount){
    if(!src || !dst || src==dst || amount<1 || amount>48 || cap<1 || cap>64)return -1;
    switch(radius){
        case 2:enhance<2>(src,dst,cap,amount);break;
        case 3:enhance<3>(src,dst,cap,amount);break;
        case 4:enhance<4>(src,dst,cap,amount);break;
        case 5:enhance<5>(src,dst,cap,amount);break;
        default:return -1;
    }
    return 0;
}

// Measure texture on one center per 8x8 neighborhood of the current frame.
// The capped laplacian prevents a few very bright edges dominating the gain.
// The 3/4 to 1 range limits changes due to a weak activity estimate.
extern "C" int strength(const uint8_t* y) {
    int activity=0;
    constexpr int count=106*59;
    for(int j=4;j<H-4;j+=8){
        const uint8_t *p=y+j*W;
        for(int i=4;i<W-4;i+=8){
            int mean=(p[i-4]+p[i+4]+p[i-4*W]+p[i+4*W]+2)>>2;
            int delta=int(p[i])-mean;
            activity+=std::min(16,delta<0?-delta:delta);
        }
    }
    return std::clamp(4+(2*activity+count/2)/count,12,16);
}
