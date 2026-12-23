// Fixed 854x480 native I420, unaligned caller buffers, no resizing or lookahead.
// The 13x13 window has reflect-101 borders. Maintain one row of column sums.
#include <immintrin.h>
#include <algorithm>
#include <cstring>
#include <cstdint>
#include <cstdlib>

namespace {
constexpr int W=854,H=480,R=6;
inline int reflect(int y) {
    return y<0 ? -y : y>=H ? 2*H-2-y : y;
}
inline __m256i samples(const uint8_t *s) {
    return _mm256_cvtepu8_epi16(_mm_loadu_si128(reinterpret_cast<const __m128i *>(s)));
}
inline __m256i words(const uint16_t *s) {
    return _mm256_loadu_si256(reinterpret_cast<const __m256i *>(s));
}
template<int K>
void sharpen(const uint8_t *s,uint8_t *d,int amount,int limit) {
    alignas(64) uint16_t storage[W+2*R+16]={};
    uint16_t *col=storage+R;
    constexpr int S=K/2;
    alignas(64) uint16_t fine[W+16];
    uint16_t *detail=fine+S;
    const __m256i weight=_mm256_set1_epi16(amount);
    const __m256i lo=_mm256_set1_epi16(-limit),hi=_mm256_set1_epi16(limit);
    for(int i=-R;i<=R;++i)
        for(int x=0;x<W;++x) col[x]+=s[reflect(i)*W+x];
    for(int y=0;y<H;++y) {
        if(y) {
            const uint8_t *plus=s+reflect(y+R)*W;
            const uint8_t *minus=s+reflect(y-R-1)*W;
            for(int x=0;x<W;++x) col[x]+=plus[x]-minus[x];
        }
        for(int i=1;i<=R;++i) {col[-i]=col[i];col[W-1+i]=col[W-1-i];}
        if constexpr(K>1) {
            for(int x=0;x<W;++x) {
                int value=0;
                #pragma GCC unroll 5
                for(int i=-S;i<=S;++i) value+=s[reflect(y+i)*W+x];
                detail[x]=value;
            }
            for(int i=1;i<=S;++i) {detail[-i]=detail[i];detail[W-1+i]=detail[W-1-i];}
        }
        // Last vector overlaps the previous stores but reads only untouched input.
        for(int o=0;o<W;o+=16) {
            const int x=std::min(o,W-16);
            auto sum=_mm256_set1_epi16(84);
            #pragma GCC unroll 13
            for(int i=-R;i<=R;++i) sum=_mm256_add_epi16(sum,words(col+x+i));
            // floor((sum+84)/169) exactly for 0..169*255 using a 16-bit reciprocal.
            auto avg=_mm256_srli_epi16(_mm256_mulhi_epu16(sum,_mm256_set1_epi16(-15899)),7);
            auto orig=samples(s+y*W+x);
            auto local=orig;
            if constexpr(K>1) {
                auto small=_mm256_set1_epi16(K*K/2);
                #pragma GCC unroll 5
                for(int i=-S;i<=S;++i) small=_mm256_add_epi16(small,words(detail+x+i));
                if constexpr(K==3) local=_mm256_mulhi_epu16(small,_mm256_set1_epi16(7282));
                if constexpr(K==5) local=_mm256_srli_epi16(_mm256_mulhi_epu16(small,_mm256_set1_epi16(20972)),3);
            }
            auto delta=_mm256_sub_epi16(local,avg);
            auto signed_gain=_mm256_mullo_epi16(delta,weight);
            auto rounded=_mm256_srai_epi16(_mm256_add_epi16(signed_gain,_mm256_set1_epi16(8)),4);
            auto correction=_mm256_min_epi16(hi,_mm256_max_epi16(lo,rounded));
            auto result=_mm256_add_epi16(orig,correction);
            auto b=_mm_packus_epi16(_mm256_castsi256_si128(result),_mm256_extracti128_si256(result,1));
            _mm_storeu_si128(reinterpret_cast<__m128i *>(d+y*W+x),b);
        }
    }
    std::memcpy(d+W*H,s+W*H,W*H/2);
}
}
extern "C" int condition(const uint8_t *s,uint8_t *d,int amount,int limit) {
    if(!s || !d || s==d || amount<0 || amount>20 || limit<0 || limit>32) return -1;
    sharpen<1>(s,d,amount,limit);
    return 0;
}

extern "C" int band(const uint8_t *s,uint8_t *d,int amount,int limit,int tap) {
    if(!s || !d || s==d || amount<0 || amount>20 || limit<0 || limit>32) return -1;
    if(tap==3) sharpen<3>(s,d,amount,limit);
    else if(tap==5) sharpen<5>(s,d,amount,limit);
    else return -1;
    return 0;
}
