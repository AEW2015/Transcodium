// Offline host implementation for the exact 1920x1080 -> 854x480 I420 case.
// Four consecutive horizontal pixels and three consecutive rows suffice.
// Keep the same single-precision evaluation order as the reference area filter.
#include <immintrin.h>
#include <algorithm>
#include <cstdint>

template<int width_in, int width_out>
struct Filter {
    static constexpr int N = (width_out+7)&-8;
    alignas(32) uint8_t pattern[4*N];
    int lane[N/4];
    alignas(32) float tap[4][N];
    Filter() {
        for (int x=0; x<N; ++x) {
            int a=std::min(x,width_out-1)*width_in;
            int b=a+width_in;
            int start=std::min(a/width_out,width_in-4);
            if (x%4==0) lane[x/4]=std::min(start,width_in-16);
            for (int k=0;k<4;++k) {
                pattern[4*x+k]=start+k-lane[x/4];
                int t=(start+k)*width_out;
                int overlap=std::max(0,std::min(t+width_out,b)-std::max(t,a));
                tap[k][x]=float(overlap)/float(width_in);
            }
        }
    }
    void row(const uint8_t *src, float *dst) const {
        const __m256i mask=_mm256_set1_epi32(255);
        for (int x=0;x<N;x+=8) {
            __m128i low=_mm_loadu_si128((const __m128i*)(src+lane[x/4]));
            __m128i high=_mm_loadu_si128((const __m128i*)(src+lane[x/4+1]));
            __m256i packed=_mm256_inserti128_si256(_mm256_castsi128_si256(low),high,1);
            __m256i ints=_mm256_shuffle_epi8(packed,_mm256_load_si256((const __m256i*)(pattern+4*x)));
            __m256 sum=_mm256_setzero_ps();
            for (int k=0;k<4;k++){
                __m256 v=_mm256_cvtepi32_ps(_mm256_and_si256(ints,mask));
                sum=_mm256_add_ps(sum,_mm256_mul_ps(v,_mm256_load_ps(tap[k]+x)));
                ints=_mm256_srli_epi32(ints,8);
            }
            _mm256_store_ps(dst+x,sum);
        }
    }
    void plane(const uint8_t *src, uint8_t *dst, int lines) const {
        alignas(32) float ring[3][N];
        int next=0;
        for (int y=0;y<lines;++y) {
            int base=y*9/4, phase=y%4;
            while(next<base+3){
                row(src+width_in*next,ring[next%3]);
                ++next;
            }
            const float *a=ring[base%3],*b=ring[(base+1)%3],*c=ring[(base+2)%3];
            float wa=(4-phase)/9.f,wb=4/9.f,wc=(1+phase)/9.f;
            int x=0;
            for(;x+8<=width_out;x+=8){
                __m256 sums=_mm256_mul_ps(_mm256_load_ps(a+x),_mm256_set1_ps(wa));
                sums=_mm256_add_ps(sums,_mm256_mul_ps(_mm256_load_ps(b+x),_mm256_set1_ps(wb)));
                sums=_mm256_add_ps(sums,_mm256_mul_ps(_mm256_load_ps(c+x),_mm256_set1_ps(wc)));
                __m256i ints=_mm256_cvtps_epi32(sums);
                __m128i words=_mm_packs_epi32(_mm256_castsi256_si128(ints),_mm256_extracti128_si256(ints,1));
                _mm_storel_epi64((__m128i*)(dst+x),_mm_packus_epi16(words,words));
            }
            for(;x<width_out;x++)
                dst[x]=(uint8_t)__builtin_lrintf(a[x]*wa+b[x]*wb+c[x]*wc);
            dst+=width_out;
        }
    }
};

extern "C" void prepare_480(const uint8_t *source, uint8_t *dest) {
    static const Filter<1920,854> y;
    static const Filter<960,427> uv;
    y.plane(source,dest,480);
    uv.plane(source+2073600,dest+854*480,240);
    uv.plane(source+2592000,dest+854*600,240);
}
