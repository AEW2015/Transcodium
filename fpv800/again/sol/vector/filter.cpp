// Native 854x480 I420. Separate input, output and 60x107 state buffers.
// Compile with -mavx2. The adjust ABI and per-tile probe state are unchanged.
#include <algorithm>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <immintrin.h>

namespace {
constexpr int W=854, H=480;
inline int reflect(int i,int n){return i<0?-i:i>=n?2*n-2-i:i;}
inline __m256i widen(const uint8_t *p) {
    return _mm256_cvtepu8_epi16(_mm_loadu_si128(reinterpret_cast<const __m128i*>(p)));
}
inline __m256i load16(const int16_t *p) {
    return _mm256_loadu_si256(reinterpret_cast<const __m256i*>(p));
}
// All rounded numerators are in [0, 255*N + N/2]. Integer reciprocals
// are exact on these intervals, checked exhaustively at compile time.
template<int N> struct Mean {
    static constexpr int M=N==49?2675:6473, S=N==49?1:3;
    static constexpr bool exact() {
        for(int i=0;i<=255*N+N/2;i++) if(((i*M)>>(16+S))!=i/N)return false;
        return true;
    }
    static_assert(exact());
    static inline __m256i divide(__m256i s) {
        return _mm256_srli_epi16(_mm256_mulhi_epu16(s,_mm256_set1_epi16(M)),S);
    }
};
// Each lane computes a horizontal box sum of the rolling vertical sums.
// 9*9*255+40=20695. Production gains span 5..20, so 16-bit products fit.
template<int R> inline __m256i pixels(const int16_t *col,const uint8_t *src,const int16_t *gain){
    constexpr int N=(2*R+1)*(2*R+1);
    auto sum=_mm256_set1_epi16(N/2);
    for(int i=-R;i<=R;i++)sum=_mm256_add_epi16(sum,load16(col+i));
    const auto p=widen(src),g=load16(gain);
    auto d=_mm256_mullo_epi16(_mm256_sub_epi16(p,Mean<N>::divide(sum)),g);
    d=_mm256_srai_epi16(_mm256_add_epi16(d,_mm256_set1_epi16(8)),4);
    const auto cap=_mm256_add_epi16(g,g);
    d=_mm256_min_epi16(_mm256_max_epi16(d,_mm256_sub_epi16(_mm256_setzero_si256(),cap)),cap);
    return _mm256_add_epi16(p,d);
}
template<int R> inline void store32(const int16_t *col,const uint8_t *src,const int16_t *gain,uint8_t *dst) {
    const auto lo=pixels<R>(col,src,gain);
    const auto hi=pixels<R>(col+16,src+16,gain+16);
    auto y=_mm256_permute4x64_epi64(_mm256_packus_epi16(lo,hi),0xd8);
    y=_mm256_min_epu8(_mm256_max_epu8(y,_mm256_set1_epi8(16)),_mm256_set1_epi8(char(235)));
    _mm256_storeu_si256(reinterpret_cast<__m256i*>(dst),y);
}
template<int R,int Code> void run(const uint8_t *in,uint8_t *out,int base,uint8_t *prev,bool start) {
    alignas(64) int16_t pad[W+64]={};
    int16_t *col=pad+32;
    alignas(64) int16_t gain[864];
    for(int k=-R;k<=R;k++) {
        const auto *row=in+reflect(k,H)*W;
        for(int x=0;x<W;x++)col[x]+=row[x];
    }
    for(int y=0;y<H;y++) {
        if(!(y&7))for(int x=0;x<W;x+=8) {
            const int cx=std::min(x+4,W-4),cy=std::min(y+4,H-4);
            const uint8_t *p=in+cy*W+cx;
            const int contrast=std::max(std::abs(p[-3]-p[3]),std::abs(p[-3*W]-p[3*W]));
            const int avg=(p[-3]+p[3]+p[-3*W]+p[3*W]+4*p[0]+4)>>3;
            const int idx=(y/8)*107+x/8;
            const int diff=start?0:std::abs(avg-int(prev[idx]));
            prev[idx]=avg;
            int boost=base;
            if constexpr(Code=='m')boost-=std::min(7,std::max(0,diff-contrast/2-5)/4);
            if constexpr(Code=='e')boost+=std::clamp((contrast-17)/4,-4,4);
            if constexpr(Code=='w')boost+=std::clamp((contrast-9)/5,-1,3);
            _mm_store_si128(reinterpret_cast<__m128i*>(gain+x),_mm_set1_epi16(boost));
        }
        if(y){
            const auto *hi=in+reflect(y+R,H)*W,*lo=in+reflect(y-R-1,H)*W;
            int x=0;
            for(;x<=W-16;x+=16) {
                const auto delta=_mm256_sub_epi16(widen(hi+x),widen(lo+x));
                _mm256_store_si256(reinterpret_cast<__m256i*>(col+x),_mm256_add_epi16(load16(col+x),delta));
            }
            for(;x<W;x++)col[x]+=int(hi[x])-int(lo[x]);
        }
        for(int i=1;i<=R;i++){col[-i]=col[i];col[W-1+i]=col[W-1-i];}
        auto *src=in+y*W; auto *dst=out+y*W;
        for(int x=0;x<=W-32;x+=32)store32<R>(col+x,src+x,gain+x,dst+x);
        // The final vector overlaps ten output samples, never the next row.
        store32<R>(col+W-32,src+W-32,gain+W-32,dst+W-32);
    }
    std::memcpy(out+W*H,in+W*H,W*H/2);
}
}
extern "C" void adjust(const uint8_t* in,uint8_t* out,int code,int base,uint8_t* prev,int start){
    switch(code){
    case 'm':run<3,'m'>(in,out,base,prev,start);break;
    case 'e':run<3,'e'>(in,out,base,prev,start);break;
    case 'w':run<4,'w'>(in,out,base,prev,start);break;
    default:run<3,0>(in,out,base,prev,start);break;
    }
}
