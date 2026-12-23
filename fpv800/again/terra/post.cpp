// Frame-local post-decoder filter, never reads source, key flags or LAST.
#include <algorithm>
#include <immintrin.h>
#include <cstdint>
#include <cstring>
namespace {
using B=uint8_t;
inline int sat(int a){return std::min(255,std::max(a,0));}
// Infer a boundary discontinuity after extrapolation from the adjacent slopes.
// Taper correction at large steps, to keep real edges intact.
template<int S,int R> inline void adjust(B *q,int cut,int amp,int slope){
    int p=q[-S],v=q[0],delta=v-p;
    const int deriv=(q[-S]-q[-2*S])+(q[S]-q[0]);
    int step=std::max(0,(std::abs(delta)*8-(delta<0?-deriv:deriv)*slope+4)>>3);
    int trim=std::min({step,std::abs(delta),std::max(0,cut-std::abs(delta))});
    int correction=(delta<0?-trim:trim)*amp;
    for(int k=0;k<R;k++){
        int weight=(R-k)*256/R;
        int offset=(correction*weight+4096)>>13;
        q[(-1-k)*S]=sat(q[(-1-k)*S]+offset);
        q[k*S]=sat(q[k*S]-offset);
    }
}
template<int W,int H,int N,int R> void seams(B* frame,int cut,int amp,int slope){
    for(int y=0;y<H;y++)for(int x=N;x<=W-R;x+=N)
        adjust<1,R>(frame+y*W+x,cut,amp,slope);
    for(int y=N;y<=H-R;y+=N){
        B* q=frame+y*W;
        for(int x=0;x<W;x++)adjust<W,R>(q+x,cut,amp,slope);
    }
}
template<int W,int H> void luma2(B* frame,int cut,int amp,int slope) {
    // 16 boundaries per gather. The endpoints in each register occupy
    // four adjacent bytes, ordered outer left, inner left, inner right, outer right.
    const auto idx=_mm512_setr_epi32(0,16,32,48,64,80,96,112,128,144,160,176,192,208,224,240);
    for(int y=0;y<H;y++)for(int x=16;x<=W-2;x+=256){
        auto start=frame+y*W+x-2;
        const auto mask=__mmask16((1u<<std::min(16,1+(W-2-x)/16))-1);
        __m512i data=_mm512_mask_i32gather_epi32(_mm512_setzero_si512(),mask,idx,start,1);
        const __m512i f=_mm512_set1_epi32(255);
        __m512i a=data&f,b=(_mm512_srli_epi32(data,8))&f,c=(_mm512_srli_epi32(data,16))&f,d=(_mm512_srli_epi32(data,24))&f;
        __m512i delta=_mm512_sub_epi32(c,b),magnitude=_mm512_abs_epi32(delta);
        __m512i derivative=_mm512_add_epi32(_mm512_sub_epi32(b,a),_mm512_sub_epi32(d,c)),sgn=_mm512_srai_epi32(delta,31);
        __m512i oriented=_mm512_sub_epi32(derivative^sgn,sgn);
        __m512i step=_mm512_srai_epi32(_mm512_add_epi32(_mm512_sub_epi32(_mm512_slli_epi32(magnitude,3),_mm512_mullo_epi32(oriented,_mm512_set1_epi32(slope))),_mm512_set1_epi32(4)),3);
        __m512i amount=_mm512_min_epi32(step,_mm512_min_epi32(magnitude,_mm512_sub_epi32(_mm512_set1_epi32(cut),magnitude)));
        amount=_mm512_max_epi32(amount,_mm512_setzero_si512());
        __m512i correction=_mm512_mullo_epi32(_mm512_sub_epi32(amount^sgn,sgn),_mm512_set1_epi32(amp));
        __m512i core=_mm512_srai_epi32(_mm512_add_epi32(correction,_mm512_set1_epi32(16)),5);
        __m512i next=_mm512_srai_epi32(_mm512_add_epi32(correction,_mm512_set1_epi32(32)),6);
        auto clip=[&](__m512i v){return _mm512_min_epi32(f,_mm512_max_epi32(v,_mm512_setzero_si512()));};
        auto result=clip(_mm512_add_epi32(a,next))|_mm512_slli_epi32(clip(_mm512_add_epi32(b,core)),8)|_mm512_slli_epi32(clip(_mm512_sub_epi32(c,core)),16)|_mm512_slli_epi32(clip(_mm512_sub_epi32(d,next)),24);
        _mm512_mask_i32scatter_epi32(start,mask,idx,result,1);
    }
}
template<int W,int H,int R> void across(B *frame,int cut,int amp,int slope) {
    constexpr int stride=R==2?16:8;
    for(int y=stride;y<=H-R;y+=stride)for(int x=0;x<W;x+=32){
        B* q=frame+y*W+x;
        __mmask32 mask=x+32<=W ? ~0u : (1u<<(W%32))-1;
        auto read=[&](const B* p){return _mm512_cvtepu8_epi16(_mm256_maskz_loadu_epi8(mask,p));};
        auto a=read(q-2*W),b=read(q-W),c=read(q),d=read(q+W);
        auto delta=_mm512_sub_epi16(c,b);
        auto deriv=_mm512_add_epi16(_mm512_sub_epi16(b,a),_mm512_sub_epi16(d,c));
        auto mag=_mm512_abs_epi16(delta);
        auto sign=_mm512_srai_epi16(delta,15);
        auto orient=_mm512_sub_epi16(deriv^sign,sign);
        auto step=_mm512_srai_epi16(_mm512_add_epi16(_mm512_set1_epi16(4),_mm512_sub_epi16(_mm512_slli_epi16(mag,3),_mm512_mullo_epi16(orient,_mm512_set1_epi16(slope)))),3);
        auto bound=_mm512_min_epi16(mag,_mm512_sub_epi16(_mm512_set1_epi16(cut),mag));
        auto amount=_mm512_max_epi16(_mm512_setzero_si512(),_mm512_min_epi16(step,bound));
        auto force=_mm512_mullo_epi16(_mm512_sub_epi16(amount^sign,sign),_mm512_set1_epi16(amp));
        auto store=[&](B*p,__m512i value){
            auto pos=_mm512_max_epi16(value,_mm512_setzero_si512());
            _mm256_mask_storeu_epi8(p,mask,_mm512_maskz_cvtusepi16_epi8(~0u,pos));
        };
        auto pair=[&](int k,__m512i v,__m512i l,__m512i r){
            store(q-W*(k+1),_mm512_add_epi16(l,v));store(q+W*k,_mm512_sub_epi16(r,v));
        };
        pair(0,_mm512_srai_epi16(_mm512_add_epi16(force,_mm512_set1_epi16(16)),5),b,c);
        if(R==2)pair(1,_mm512_srai_epi16(_mm512_add_epi16(force,_mm512_set1_epi16(32)),6),a,d);
        else{
            // Chroma C=48 and gain=14 bound |force| to 336.
            auto tail=_mm512_mullo_epi16(force,_mm512_set1_epi16(85));
            pair(1,_mm512_srai_epi16(_mm512_add_epi16(tail,_mm512_set1_epi16(2048)),12),a,d);
            pair(2,_mm512_srai_epi16(_mm512_add_epi16(tail,_mm512_set1_epi16(4096)),13),read(q-3*W),read(q+2*W));
        }
    }
}
template<int W,int H> void chroma48(B *frame) {
    // These encoders send one value per chroma block. Safely retain the
    // scalar fallback if a different decoder supplies varying rows.
    for(int y=0;y<H;y+=8){
        auto p=frame+y*W;
        bool same=true;
        for(int k=1;k<8;k++)if(std::memcmp(p,p+k*W,W)){same=false;break;}
        for(int k=0;k<(same?1:8);k++)for(int x=8;x<=W-3;x+=8)adjust<1,3>(p+k*W+x,48,14,1);
        if(same)for(int k=1;k<8;k++)std::memcpy(p+k*W,p,W);
    }
    across<W,H,3>(frame,48,14,1);
}

// Optional bounded local contrast after removing block discontinuities.
template<int W,int H,int R> void detail(const B* __restrict src,B* __restrict dst,int amp,int cap){
    constexpr int span=2*R+1, area=span*span;
    alignas(64) uint16_t acc[W+64]={};
    uint16_t *v=acc+32;
    static_assert(W==854);
    constexpr int shift=R==1?0:R==5?3:1;
    constexpr int recip=((65536<<shift)+area-1)/area;
    auto unpack=[](const B* p,int x){
        __m256i bytes=x+32<=W ? _mm256_loadu_si256(reinterpret_cast<const __m256i*>(p+x)):
                                 _mm256_maskz_loadu_epi8((1u<<(W%32))-1,p+x);
        return _mm512_cvtepu8_epi16(bytes);
    };
    for(int y=-R;y<=R;y++){
        auto p=src+std::max(0,y)*W;
        for(int x=0;x<W;x+=32)
            _mm512_store_si512(v+x,_mm512_add_epi16(_mm512_load_si512(v+x),unpack(p,x)));
    }
    for(int y=0;y<H;y++){
        if(y){
            auto top=src+std::max(0,y-R-1)*W;
            auto bot=src+std::min(H-1,y+R)*W;
            for(int x=0;x<W;x+=32){
                auto dv=_mm512_sub_epi16(unpack(bot,x),unpack(top,x));
                _mm512_store_si512(v+x,_mm512_add_epi16(_mm512_load_si512(v+x),dv));
            }
        }
        for(int k=1;k<=R;k++){v[-k]=v[0];v[W-1+k]=v[W-1];}
        auto s=src+y*W;auto d=dst+y*W;
        for(int x=0;x<W;x+=32){
            auto sum=_mm512_set1_epi16(area/2);
            for(int k=-R;k<=R;k++)
                sum=_mm512_add_epi16(sum,_mm512_loadu_si512(v+x+k));
            auto avg=_mm512_srli_epi16(_mm512_mulhi_epu16(sum,_mm512_set1_epi16(recip)),shift);
            auto pixel=unpack(s,x);
            auto delta=_mm512_sub_epi16(pixel,avg);
            auto scaled=_mm512_add_epi16(_mm512_mullo_epi16(delta,_mm512_set1_epi16(amp)),_mm512_set1_epi16(8));
            auto lift=_mm512_max_epi16(_mm512_set1_epi16(-cap),_mm512_min_epi16(_mm512_set1_epi16(cap),_mm512_srai_epi16(scaled,4)));
            auto value=_mm512_max_epi16(_mm512_add_epi16(lift,pixel),_mm512_setzero_si512());
            auto result=_mm512_maskz_cvtusepi16_epi8(~0u,value);
            if(x+32<=W)_mm256_storeu_si256(reinterpret_cast<__m256i*>(d+x),result);
            else _mm256_mask_storeu_epi8(d+x,(1u<<(W%32))-1,result);
        }
    }
}
constexpr int W=854,H=480,L=W*H;
}
extern "C" int apply_filter(const B* src,B* dst,B* scratch,
        int radius,int cutoff,int amplitude,int slope,int chroma,int local,int boost,int cap){
    if(!src||!dst||!scratch||src==dst||src==scratch||dst==scratch)return -1;
    B *y=local?scratch:dst;
    std::memcpy(y,src,L);
    std::memcpy(dst+L,src+L,L/2);
    if(radius==2){luma2<W,H>(y,cutoff,amplitude,slope);across<W,H,2>(y,cutoff,amplitude,slope);}
    if(radius==3)seams<W,H,16,3>(y,cutoff,amplitude,slope);
    if(radius==4)seams<W,H,16,4>(y,cutoff,amplitude,slope);
    if(radius==5)seams<W,H,16,5>(y,cutoff,amplitude,slope);
    if(radius==6)seams<W,H,16,6>(y,cutoff,amplitude,slope);
    if(radius==8)seams<W,H,16,8>(y,cutoff,amplitude,slope);
    for(int p=0;p<2;p++)if(chroma==48)chroma48<W/2,H/2>(dst+L+p*L/4);else if(chroma)seams<W/2,H/2,8,3>(dst+L+p*L/4,chroma,14,1);
    if(local==1)detail<W,H,1>(y,dst,boost,cap);
    if(local==2)detail<W,H,2>(y,dst,boost,cap);
    if(local==3)detail<W,H,3>(y,dst,boost,cap);
    if(local==5)detail<W,H,5>(y,dst,boost,cap);
    return 0;
}
