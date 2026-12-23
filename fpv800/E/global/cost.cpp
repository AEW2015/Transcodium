// Full-resolution unsigned luma SAD. Every candidate is tested at every
// visible sample. An out-of-picture patch uses the center candidate.
#include <emmintrin.h>
#include <stdint.h>
#include <string.h>
constexpr int W=854,H=480,PITCH=896,COLS=54,ROWS=30,N=COLS*ROWS;
static inline __m128i row(const uint8_t *p, bool partial) {
    if(!partial) return _mm_loadu_si128((const __m128i*)p);
    uint64_t v=0;
    memcpy(&v,p,6);
    return _mm_cvtsi64_si128(v);
}
template<bool partial> static inline uint32_t block(const uint8_t *src,const uint8_t *ref) {
    __m128i a=_mm_setzero_si128();
    for(int i=0;i<16;i++)
        a=_mm_add_epi64(a,_mm_sad_epu8(row(src+W*i,partial),row(ref+PITCH*i,partial)));
    return _mm_cvtsi128_si32(a)+_mm_cvtsi128_si32(_mm_srli_si128(a,8));
}
extern "C" void costs(const uint8_t *src,const uint8_t *ref,
                      const int *grid,int count,uint32_t *full,uint32_t *totals) {
    for(int j=0;j<count;j++) {
        int dx=grid[2*j],dy=grid[2*j+1];
        uint32_t sum=0;
        for(int by=0;by<ROWS;by++) {
            int y=16*by;
            bool row_ok=y+dy>=0 && y+dy+16<=H;
            for(int bx=0;bx<COLS;bx++) {
                int x=16*bx,k=by*COLS+bx;
                int w=bx==COLS-1?6:16;
                uint32_t value;
                if(!row_ok || x+dx<0 || x+dx+w>W) value=full[k];
                else {
                    auto a=src+y*W+x,b=ref+(y+dy)*PITCH+x+dx;
                    value=bx==COLS-1?block<true>(a,b):block<false>(a,b);
                }
                if(j<9) full[j*N+k]=value;
                sum+=value;
            }
        }
        totals[j]=sum;
    }
}
