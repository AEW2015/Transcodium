// Independent SSE2 integer reference tracking, all interior 16x16 blocks.
#include <emmintrin.h>
#include <algorithm>
#include <cmath>
#include <cassert>
#include <cstdio>
#include <cstdint>
using namespace std;
constexpr int W=320,H=240,T=30,B=W*H*3/2,R=24,N=2*R+1;
static uint8_t raw[2][B*T];
inline int sad(const uint8_t* a,const uint8_t* b){
    __m128i s=_mm_setzero_si128();
    for(int i=0;i<16;++i)
        s=_mm_add_epi64(s,_mm_sad_epu8(_mm_loadu_si128((const __m128i*)(a+i*W)),_mm_loadu_si128((const __m128i*)(b+i*W))));
    return _mm_cvtsi128_si32(s)+_mm_cvtsi128_si32(_mm_srli_si128(s,8));
}
struct Match{int x,y,cost;};
static Match search(const uint8_t* p,int *table=nullptr){
    Match best={0,0,65536};
    for(int y=-R;y<=R;++y)for(int x=-R;x<=R;++x){
        int c=sad(p,p-B+y*W+x);
        if(table)*table++=c;
        if(c<best.cost || (c==best.cost && x*x+y*y<best.x*best.x+best.y*best.y))
            best={x,y,c};
    }
    return best;
}
int main(){
    assert(fread(raw,1,sizeof(raw),stdin)==sizeof(raw)&&fgetc(stdin)==EOF);
    for(int f=1;f<T;++f){
        for(int y=32;y<H-32;y+=16)for(int x=32;x<W-32;x+=16){
            const int base=f*B+y*W+x;
            int c[N*N];
            Match a=search(raw[0]+base,c);
            if(abs(a.x)==R || abs(a.y)==R || a.cost>12*256)continue;
            int margin=65536;
            for(int j=-R;j<=R;++j)for(int i=-R;i<=R;++i)
                if(max(abs(i-a.x),abs(j-a.y))>1)margin=min(margin,c[(j+R)*N+i+R]-a.cost);
            if(margin<256)continue;
            if(hypot(a.x,a.y)<8 || c[N*N/2]-a.cost<512)continue;
            printf("%d %d %d %d %d %d %d",f,x,y,a.x,a.y,a.cost,margin);
            for(int k=1;k<=1;k++){
                Match b=search(raw[k]+base);
                printf(" %d %d",b.x,b.y);
            }
            puts("");
        }
    }
}
