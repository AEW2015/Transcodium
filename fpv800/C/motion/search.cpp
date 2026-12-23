// Compare a fixed reconstructed LAST to the *current* unencoded native luma.
// Bound every candidate to the visible area. The last column has 6 pixels.
#include <algorithm>
#include <array>
#include <cstdint>
#include <cstring>
#include <immintrin.h>
#include <cstdlib>

namespace {
constexpr int width=854, height=480, stride=896, methods=12, fields=6;
template<bool partial> inline __m128i load(const uint8_t *p) {
    if constexpr(partial) {
        uint64_t x=0;
        std::memcpy(&x,p,6);
        return _mm_cvtsi64_si128(x);
    } else return _mm_loadu_si128((const __m128i*)p);
}
template<bool partial> int sad(const __m128i *a,const uint8_t *b) {
    __m128i acc=_mm_setzero_si128();
    for(int j=0;j<16;++j)
        acc=_mm_add_epi64(acc,_mm_sad_epu8(a[j],load<partial>(b+j*stride)));
    return _mm_cvtsi128_si32(acc)+_mm_cvtsi128_si32(_mm_srli_si128(acc,8));
}
template<bool partial>
void block(const uint8_t *image,const uint8_t *last,int x,int y,uint64_t *out) {
    constexpr int size=partial ? 6:16;
    const uint8_t* base=last+y*stride+x;
    alignas(16) __m128i src[16];
    for(int i=0;i<16;i++) src[i]=load<partial>(image+(y+i)*width+x);
    int costs[methods]={}, hits[methods]={};
    const int fixed=sad<partial>(src,base);
    // Each exact-radius ring contributes to all larger windows later.
    // entries 1..5 are radii 1 2 4 8 16 and strides 1. 6..9: 2 4 8 16
    // at stride 2. 10 is 16-aligned only, 11 is the R4-even diamond.
    std::fill_n(costs,methods,fixed);
    std::fill_n(hits,methods,1);
    for(int dy=std::max(-16,-y);dy<=std::min(16,height-16-y);++dy) {
        const int ay=std::abs(dy);
        const uint8_t *row=base+dy*stride;
        for(int dx=std::max(-16,-x);dx<=std::min(16,width-size-x);++dx) {
            const int ax=std::abs(dx), r=std::max(ax,ay);
            if(r==0)continue;
            const int v=sad<partial>(src,row+dx);
            const int i=1+(r>1)+(r>2)+(r>4)+(r>8);
            costs[i]=std::min(costs[i],v);
            ++hits[i];
            if((ax|ay)%2==0) {
                costs[i+4]=std::min(costs[i+4],v);
                ++hits[i+4];
                if((ax|ay)%16==0) {
                    costs[10]=std::min(costs[10],v);
                    ++hits[10];
                }
                if(ax+ay<=4) {
                    costs[11]=std::min(costs[11],v);
                    ++hits[11];
                }
            }
        }
    }
    for(int i=0;i<methods;++i) {
        if((i>=2 && i<=5) || (i>=7 && i<=9)) {
            costs[i]=std::min(costs[i],costs[i-1]);
            hits[i]+=hits[i-1]-1;
        }
        const bool clear_win = fixed-costs[i] >= 16*size;
        out[fields*i+0]+=costs[i];
        out[fields*i+1]+=hits[i];
        out[fields*i+2]+=fixed>costs[i];
        out[fields*i+3]+=clear_win;
        out[fields*i+4]+=clear_win ? costs[i] : fixed;
        out[fields*i+5]+=1;
    }
}
}
extern "C" void search_luma(const uint8_t *src,const uint8_t *dec,uint64_t *out) {
    for(int y=0;y<height;y+=16) {
        for(int x=0;x+16<=width;x+=16) block<false>(src,dec,x,y,out);
        block<true>(src,dec,848,y,out);
    }
}
