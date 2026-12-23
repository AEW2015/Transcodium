// Host preparation before 854x480 I420 input. Only 60*107 probe means persist.
// AVX2 pixel arithmetic is adapted from again/sol/vector/filter.cpp.
#include <algorithm>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#ifndef REFERENCE
#include <immintrin.h>
#endif

namespace {
using U=uint8_t;
constexpr int W=854,H=480,C=107,R=60;
inline int reflect(int i,int n){return i<0?-i:i>=n?2*n-2-i:i;}

// Match each 64x32 luma region against 25 translations on the probe grid.
// No frame history other than the previous grid. Low residual after a pan
// is treated like stable content. Region edges use only in-bounds shifts.
inline int cost(const U* now,const U* ref){
    int sum=0;
    for(int r=0;r<4;r++,now+=C,ref+=C){
#ifdef REFERENCE
        for(int x=0;x<8;x++)sum+=std::abs(int(now[x])-int(ref[x]));
#else
        auto a=_mm_loadl_epi64(reinterpret_cast<const __m128i*>(now));
        auto b=_mm_loadl_epi64(reinterpret_cast<const __m128i*>(ref));
        sum+=_mm_cvtsi128_si32(_mm_sad_epu8(a,b));
#endif
    }
    return sum;
}
inline void analyze(const U* in,U* prev,bool start,int base,U* map){
    alignas(64) U sample[C*R];
    for(int y=0;y<R;y++)for(int x=0;x<C;x++){
        const auto* p=in+(8*y+4)*W+std::min(8*x+4,W-4);
        sample[y*C+x]=(4*p[0]+p[-3]+p[3]+p[-3*W]+p[3*W]+4)>>3;
    }
    for(int y=0;y<R;y+=4)for(int x=0;x<C;x+=8){
        int sx=std::min(x,C-8);
        int v=y*C+sx;
        int residual=0;
        if(!start){
            int best=cost(sample+v,prev+v);
            if(best>8*32){
                for(int j=std::max(-2,-y);j<=std::min(2,R-4-y);j++)
                    for(int i=std::max(-2,-sx);i<=std::min(2,C-8-sx);i++){
                        best=std::min(best,cost(sample+v,prev+v+j*C+i));
                    }
            }
            residual=(best+16)>>5;
        }
        int loss=std::clamp((residual-8)/3,0,10);
        for(int yy=y;yy<y+4;yy++)for(int xx=x;xx<std::min(C,x+8);xx++){
            const auto* p=in+(yy*8+4)*W+std::min(xx*8+4,W-4);
            const int a=p[-3*W-3],b=p[-3*W],c=p[-3*W+3];
            const int d=p[-3],e=p[0],f=p[3];
            const int g=p[3*W-3],h=p[3*W],i=p[3*W+3];
            const int contrast=std::max(std::abs(f-d),std::abs(h-b));
            int gain=base+std::clamp((contrast-17)/4,-4,4);
            // Four 2x2 gradient estimates. A single diagonal edge has
            // roughly parallel gradients. Strong nonparallel pairs
            // indicate a junction worth preserving across frames.
            int x0=(b-a)+(e-d), y0=(d-a)+(e-b);
            int x1=(c-b)+(f-e), y1=(e-b)+(f-c);
            int x2=(e-d)+(h-g), y2=(g-d)+(h-e);
            int x3=(f-e)+(i-h), y3=(h-e)+(i-f);
            int det=std::max(std::abs(x0*y3-x3*y0),std::abs(x1*y2-x2*y1));
            int total=std::abs(x0)+std::abs(y0)+std::abs(x1)+std::abs(y1)
                    +std::abs(x2)+std::abs(y2)+std::abs(x3)+std::abs(y3);
            int coherent=std::abs(x0+x1+x2+x3)+std::abs(y0+y1+y2+y3);
            bool corner=det>10*(total+32);
            bool edge=contrast>=18 && 4*coherent>=3*total;
            // Leave stable edges intact. Avoid spending enhancement
            // on rapidly changing, directionally inconsistent texture.
            if(corner) gain=std::min(21,gain+2);
            else if(edge) gain-=loss/4;
            else gain-=loss+(loss>>1);
            map[yy*C+xx]=std::max(0,gain);
        }
    }
    std::memcpy(prev,sample,sizeof(sample));
}
#ifndef REFERENCE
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
// 9*9*255+40=20695. Production gains span 0..21, so 16-bit products fit.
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
#endif

void condition(const U* in,U* out,int base,U* prev,bool start){
    alignas(64) U map[C*R];
    analyze(in,prev,start,base,map);
#ifdef REFERENCE
    for(int y=0;y<H;y++)for(int x=0;x<W;x++){
        int sum=24;
        for(int j=-3;j<=3;j++)for(int k=-3;k<=3;k++)
            sum+=in[reflect(y+j,H)*W+reflect(x+k,W)];
        const int p=in[y*W+x],amount=map[y/8*C+x/8];
        const int delta=std::clamp(((p-sum/49)*amount+8)>>4,-amount*2,amount*2);
        out[y*W+x]=std::clamp(p+delta,16,235);
    }
#else
    alignas(64) int16_t pad[W+64]={};
    int16_t *col=pad+32;
    alignas(64) int16_t gain[C*8];
    for(int k=-3;k<=3;k++){
        const auto* row=in+reflect(k,H)*W;
        for(int x=0;x<W;x++)col[x]+=row[x];
    }
    for(int y=0;y<H;y++){
        if(!(y&7))for(int x=0;x<C;++x)
            _mm_store_si128(reinterpret_cast<__m128i*>(gain+8*x),_mm_set1_epi16(map[(y>>3)*C+x]));
        if(y){
            const auto *hi=in+reflect(y+3,H)*W,*lo=in+reflect(y-4,H)*W;
            int x=0;
            for(;x<=W-16;x+=16){
                const auto diff=_mm256_sub_epi16(widen(hi+x),widen(lo+x));
                _mm256_store_si256(reinterpret_cast<__m256i*>(col+x),_mm256_add_epi16(load16(col+x),diff));
            }
            for(;x<W;x++)col[x]+=int(hi[x])-int(lo[x]);
        }
        for(int i=1;i<=3;i++){col[-i]=col[i];col[W-1+i]=col[W-1-i];}
        auto *src=in+y*W;auto *dst=out+y*W;
        for(int x=0;x<=W-32;x+=32)store32<3>(col+x,src+x,gain+x,dst+x);
        store32<3>(col+W-32,src+W-32,gain+W-32,dst+W-32);
    }
#endif
    std::memcpy(out+W*H,in+W*H,W*H/2);
}
}
// Caller supplies distinct 614880-byte I420 buffers, 6420-byte state and
// the normal _strength result. Invoke only for the j variant.
extern "C" void adjust(const U* in,U* out,int code,int base,U* prev,int start){
    if(code!='j'||!in||!out||!prev||in==out||base<12||base>16)std::abort();
    condition(in,out,base,prev,start!=0);
}
