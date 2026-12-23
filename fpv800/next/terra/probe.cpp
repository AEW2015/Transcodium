// Fixed-reconstruction luma predictor screen. Never drives the encoder.
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <algorithm>
#include <array>
#include <immintrin.h>
using u8=uint8_t;
using u64=uint64_t;
constexpr int W=854,H=480,R=896,N=16;
enum {Center,Nine,X11,X15,W25,H13,H17,H25,H81,H289,Age2,Age2Grid,Age2Select,Key,KeyGrid,KeySelect};
struct Vec {int x,y,r;};
static bool same(Vec a,Vec b) {return a.x==b.x && a.y==b.y && a.r==b.r;}
constexpr int dx[]={0,-16,16,0,0,-16,16,-16,16,-32,32,-32,32,-32,32};
constexpr int dy[]={0,0,0,-16,16,-16,-16,16,16,0,0,-16,-16,16,16};

// Match the six-neighbour spatial ranking for single-LAST vectors. For
// alternate refs the price is approximate, with separate histories by index.
struct History {
    Vec m[32][56]{};
    Vec guess(int x,int y,int ref)const {
        bool valid[]={y>0,x>0,y>0 && x+1<56 && !((x&1)&&(y&1)) && !((x&3)==3 && (y&2)),x>0&&y>0,y>=2,x>=2};
        int w[]={4,4,1,1,2,2},i[]={y-1,y,y-1,y-1,y-2,y},j[]={x,x-1,x+1,x-1,x,x-2};
        Vec v[6]{};
        for(int k=0;k<6;++k)if(valid[k]) {v[k]=m[i[k]][j[k]];valid[k]=v[k].r==ref;}
        int best=0;Vec p={0,0,ref};
        for(int k=0;k<3;++k)if(valid[k]){
            int score=0;for(int q=0;q<6;++q)if(valid[q]&&same(v[k],v[q]))score+=w[q];
            if(score>best){p=v[k];best=score;}
        }
        return p;
    }
};
inline int bits(Vec v,Vec predictor) {
    if(v.x==0 && v.y==0)return 0;
    if(same(v,predictor))return 1;
    int n=2;
    for(int k:{v.x-predictor.x,v.y-predictor.y})if(k)n+=std::max(5,12+31-__builtin_clz(unsigned(std::abs(k)))-4);
    return n;
}
template<bool partial> static inline __m128i load(const u8* p) {
    if constexpr(!partial)return _mm_loadu_si128((const __m128i*)p);
    uint64_t x=0;std::memcpy(&x,p,6);return _mm_cvtsi64_si128(x);
}
template<bool partial> static int sad(const __m128i *s, const u8 *r) {
    __m128i a=_mm_setzero_si128();
    for(int t=0;t<16;++t)a=_mm_add_epi64(a,_mm_sad_epu8(s[t],load<partial>(r+t*R)));
    return _mm_cvtsi128_si32(a)+_mm_cvtsi128_si32(_mm_srli_si128(a,8));
}
struct Entry {Vec v;int sad;};
template<bool partial> void screen(const u8 *src,const u8 *raw,const u8 **ref,History *priors,int x,int y,u64 *out) {
    constexpr int w=partial?6:16;
    const int n=w*16,X=x*16,Y=y*16;
    alignas(16) __m128i s[16],orig[16];
    for(int j=0;j<16;++j){s[j]=load<partial>(src+(Y+j)*W+X);orig[j]=load<partial>(raw+(Y+j)*W+X);}
    Entry pool[384];
    int num=0;
    auto add=[&](int a,int b,int r) {
        if(X+a<0||X+w+a>W||Y+b<0||Y+b+16>H||!ref[r])return;
        pool[num++]={{a,b,r},sad<partial>(s,ref[r]+(Y+b)*R+X+a)};
    };
    int candidates[N][340]{},counts[N]{};
    auto push=[&](int p,int start,int end){for(int k=start;k<end;++k)candidates[p][counts[p]++]=k;};
    add(0,0,0);push(Center,0,1);
    for(int j=1;j<9;++j)add(dx[j],dy[j],0);
    const int nine=num;
    for(int p=1;p<N;++p)push(p,0,nine);
    for(int j=9;j<15;++j){int old=num;add(dx[j],dy[j],0);if(j<11)push(X11,old,num);push(X15,old,num);}
    for(int b:{-32,32})for(int a=-32;a<=32;a+=16)add(a,b,0);
    push(W25,nine,num);
    for(int b=-16;b<=16;b+=2)for(int a=-16;a<=16;a+=2) {
        if(a%16==0&&b%16==0)continue;
        int old=num;add(a,b,0);
        if(a%8==0&&b%8==0){
            if(std::abs(a)+std::abs(b)==8)push(H13,old,num);
            if(std::max(std::abs(a),std::abs(b))==8)push(H17,old,num);
            push(H25,old,num);
        }
        if(a%4==0&&b%4==0)push(H81,old,num);
        push(H289,old,num);
    }
    int last=pool[0].sad;
    for(int k=1;k<nine;++k)last=std::min(last,pool[k].sad);
    for(int r=1;r<=2;r++){
        int old=num;
        for(int k=0;k<9;++k)add(dx[k],dy[k],r);
        int p=r==1?Age2:Key;
        if(old<num)push(p,old,old+1);
        push(p+1,old,num);
        if(last>=16*n)push(p+2,old,num);
    }
    // Two modes per option: H's 4-level threshold, and a common price
    // of 64 SAD units/bit. A second ref pays 1 bit/block + 2 when selected.
    for(int p=0;p<N;++p)for(int mode=0;mode<2;++mode){
        int z=2*p+mode;auto &history=priors[z];
        int alt=p>=Key?2:p>=Age2?1:0;
        Vec pred=history.guess(x,y,0);
        Vec other=alt?history.guess(x,y,alt):pred;
        auto price=[&](Vec v){return bits(v,v.r?other:pred)+(alt && ref[alt]?1:0)+(v.r?2:0);};
        int raw_min=pool[0].sad,win=0,score=pool[0].sad+mode*64*price(pool[0].v);
        for(int j=1;j<counts[p];++j){
            int k=candidates[p][j];
            int cost=pool[k].sad+mode*64*price(pool[k].v);
            if(cost<score){score=cost;win=k;}
            raw_min=std::min(raw_min,pool[k].sad);
        }
        if(!mode && pool[0].sad-pool[win].sad<4*n)win=0;
        auto chosen=pool[win];auto v=chosen.v;
        history.m[y][x]=v;
        int vbits=price(v);
        int absolute=sad<partial>(orig,ref[v.r]+(Y+v.y)*R+X+v.x);
        u64 *a=out+z*16;
        a[0]++;a[1]+=n;a[2]+=raw_min;a[3]+=chosen.sad;a[4]+=absolute;
        a[5]+=vbits;a[6]+=vbits*64+chosen.sad;a[7]+=counts[p];
        a[8]+=v.x!=0||v.y!=0; a[9]+=v.r!=0;
        a[10]+=std::max(std::abs(v.x),std::abs(v.y))>16;
        a[11]+=v.x%16!=0||v.y%16!=0;
        a[12]+=last>=16*n;a[13]+=(last>=16*n&&v.r!=0);
        a[14]+=counts[p]>nine;
        a[15]+=(v.x||v.y)&&same(v,v.r?other:pred);
    }
}
extern "C" void sweep(const u8 *src,const u8 *raw,const u8 *prev,const u8 *two,const u8 *key,u64 *out) {
    const u8* refs[]={prev,two,key};
    History h[N*2]{};
    for(int sy=0;sy<32;sy+=4)for(int sx=0;sx<56;sx+=4)for(int k=0;k<16;++k){
        int x=sx+(k&1)+((k&4)>>1),y=sy+((k&2)>>1)+((k&8)>>2);
        if(y>=30||x>53)continue;
        if(x==53)screen<true>(src,raw,refs,h,x,y,out);
        else screen<false>(src,raw,refs,h,x,y,out);
    }
}
