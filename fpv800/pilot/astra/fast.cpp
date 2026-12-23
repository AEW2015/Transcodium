// Exact SIMD specialization of the calibrated texture >= 14 rule.
#include "adaptive.cpp"
namespace {
using V=__m512i;
inline V add(V a,V b){return _mm512_add_epi16(a,b);}
inline V sub(V a,V b){return _mm512_sub_epi16(a,b);}
inline V mul(V a,V b){return _mm512_mullo_epi16(a,b);}
inline V mag(V a){return _mm512_abs_epi16(a);}
inline V val(int a){return _mm512_set1_epi16(a);}
inline V low(V a){return a&val(255);}
inline V high(V a){return _mm512_srli_epi16(a,8);}
inline V along16(V a){
    const auto neighbor=_mm512_bslli_epi128(a,2);
    return mag(_mm512_maskz_sub_epi16(0xeeeeeeee,a,neighbor));
}
inline V force32(V a,V b,V c,V d,int &light,int mask){
    const V texture=add(mag(sub(b,a)),mag(sub(d,c)));
    const V activity=add(texture,add(along16(b),along16(c)));
    const V pairs=_mm512_madd_epi16(activity,val(1));
    const V both=_mm512_add_epi32(pairs,_mm512_shuffle_epi32(pairs,_MM_PERM_CDAB));
    const __mmask16 mild=_mm512_cmpge_epi32_mask(both,_mm512_set1_epi32(14*4));
    light+=__builtin_popcount(mild&mask)/2;
    const V cut=_mm512_mask_blend_epi32(mild,val(34),val(28));
    const V amp=_mm512_mask_blend_epi32(mild,val(14),val(12));
    const V slope=_mm512_mask_blend_epi32(mild,val(6),val(1));
    const V delta=sub(c,b);
    const V sign=_mm512_srai_epi16(delta,15);
    const V deriv=add(sub(b,a),sub(d,c));
    const V oriented=sub(deriv^sign,sign);
    const V magnitude=mag(delta);
    const V step=_mm512_srai_epi16(add(val(4),sub(_mm512_slli_epi16(magnitude,3),mul(oriented,slope))),3);
    const V bound=_mm512_min_epi16(magnitude,sub(cut,magnitude));
    const V amount=_mm512_max_epi16(_mm512_setzero_si512(),_mm512_min_epi16(step,bound));
    return mul(sub(amount^sign,sign),amp);
}
template<int K> inline V correction(V force){
    // mulhrs uses ((force * gain) + 16384) >> 15. Exactly the same
    // signed rounding as the scalar gain = (4-K) * 64, shift = 13.
    return _mm512_mulhrs_epi16(force,val((4-K)*256));
}
inline V pack(V a,V b){
    const auto order=_mm512_set1_epi64(0x0b030a0209010800ULL);
    const auto order_full=_mm512_mask_add_epi8(order,0xff00ff00ff00ff00ULL,order,_mm512_set1_epi8(4));
    return _mm512_shuffle_epi8(_mm512_packus_epi16(a,b),order_full);
}
// Transpose four samples by four 16-bit words per 64-bit sublane.
// The inverse is the same operation.
inline void transpose(V &a,V &b,V &c,V &d){
    auto ab=_mm512_unpacklo_epi16(a,b);
    auto cd=_mm512_unpacklo_epi16(c,d);
    auto ef=_mm512_unpackhi_epi16(a,b);
    auto gh=_mm512_unpackhi_epi16(c,d);
    auto p=_mm512_unpacklo_epi32(ab,cd);
    auto q=_mm512_unpackhi_epi32(ab,cd);
    auto r=_mm512_unpacklo_epi32(ef,gh);
    auto s=_mm512_unpackhi_epi32(ef,gh);
    a=_mm512_unpacklo_epi64(p,r); b=_mm512_unpackhi_epi64(p,r);
    c=_mm512_unpacklo_epi64(q,s); d=_mm512_unpackhi_epi64(q,s);
}
inline int vector_seams(B* plane){
    const auto index=_mm256_setr_epi32(0,16,32,48,64,80,96,112);
    int light=0;
    for(int y=0;y<H;y+=4)for(int x=16;x<=W-4;x+=8*16){
        const int n=std::min(8,1+(W-4-x)/16);
        const auto mask=__mmask8((1<<n)-1);
        B* p=plane+y*W+x-4;
        auto read=[&](int j){return _mm512_mask_i32gather_epi64(_mm512_setzero_si512(),mask,index,p+j*W,1);};
        auto write=[&](int j,V data){_mm512_mask_i32scatter_epi64(p+j*W,mask,index,data,1);};
        V left=read(0),mid=read(1),right=read(2),tail=read(3);
        transpose(left,mid,right,tail);
        const V f=force32(low(mid),high(mid),low(right),high(right),light,(1<<(2*n))-1);
        left=pack(add(low(left),correction<3>(f)),add(high(left),correction<2>(f)));
        mid=pack(add(low(mid),correction<1>(f)),add(high(mid),correction<0>(f)));
        right=pack(sub(low(right),correction<0>(f)),sub(high(right),correction<1>(f)));
        tail=pack(sub(low(tail),correction<2>(f)),sub(high(tail),correction<3>(f)));
        transpose(left,mid,right,tail);
        write(0,left);write(1,mid);write(2,right);write(3,tail);
    }
    for(int y=16;y<=H-4;y+=16){
        int x=0;
        for(;x<=W-32;x+=32){
            B* q=plane+y*W+x;
            auto read=[&](int i){return _mm512_cvtepu8_epi16(_mm256_loadu_si256(reinterpret_cast<const __m256i*>(q+i*W)));};
            auto write=[&](int i,V data){
                auto pos=_mm512_max_epi16(data,_mm512_setzero_si512());
                _mm256_storeu_si256(reinterpret_cast<__m256i*>(q+i*W),_mm512_cvtusepi16_epi8(pos));
            };
            const V a=read(-2),b=read(-1),c=read(0),d=read(1);
            const V f=force32(a,b,c,d,light,65535);
            write(-4,add(read(-4),correction<3>(f)));write(3,sub(read(3),correction<3>(f)));
            write(-3,add(read(-3),correction<2>(f)));write(2,sub(read(2),correction<2>(f)));
            write(-2,add(a,correction<1>(f)));write(1,sub(d,correction<1>(f)));
            write(-1,add(b,correction<0>(f)));write(0,sub(c,correction<0>(f)));
        }
        for(;x<=W-4;x+=4)light+=segment<W,1>(plane+y*W+x,2,14);
        B tail[16];
        for(int r=-2;r<2;r++)for(int i=0;i<4;i++)tail[4*(r+2)+i]=plane[(y+r)*W+x+i/2];
        const bool light_tail=mild<4,1>(tail+8,2,14);
        light+=light_tail;
        for(;x<W;x++)adjust<W,4>(plane+y*W+x,light_tail?28:34,light_tail?12:14,light_tail?1:6);
    }
    return light;
}
}
extern "C" int apply_fast(const B *src,B *dst,B *scratch){
    if(!src||!dst||!scratch||src==dst||src==scratch||dst==scratch)return -1;
    std::memcpy(scratch,src,L);
    std::memcpy(dst+L,src+L,L/2);
    int n=vector_seams(scratch);
    for(int p=0;p<2;p++)chroma48<W/2,H/2>(dst+L+p*L/4);
    detail<W,H,1>(scratch,dst,12,20);
    return n;
}
