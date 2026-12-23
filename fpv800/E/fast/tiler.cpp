// Copy just the visible pixels. Tiler allocates its one neutral buffer per
// geometry, so the border and transport tail never need to be regenerated.
#include <cstdint>
#include <cstring>

namespace {
template<int stride,int target,int bytes,int rows>
inline void plane(const uint8_t *s,uint8_t *d) {
    for (int j=0;j<rows;j++) std::memcpy(d+j*target,s+j*stride,bytes);
}

template<int W,int H,int w,int h>
inline void block(const uint8_t *s,uint8_t *d,int x,int y) {
    plane<W,16,w,h>(s+y*W+x,d);
    const uint8_t *u=s+W*H+(y/2)*(W/2)+x/2;
    plane<W/2,8,w/2,h/2>(u,d+256);
    plane<W/2,8,w/2,h/2>(u+W*H/4,d+320);
}

template<int W,int H>
void tile(const uint8_t * __restrict src, uint8_t * __restrict dest) {
    static_assert((W==640 && H==360) || (W==854 && H==480) || (W==960 && H==540) || (W==1280 && H==720) || (W==1920 && H==1080));
    for (int sy=0;sy<H;sy+=64)
        for (int sx=0;sx<W;sx+=64)
            for (int b=0;b<16;++b,dest+=(H==1080 ? 384 : 640)) {
                const int x=sx+((b&1)<<4)+((b&4)<<3);
                const int y=sy+((b&2)<<3)+((b&8)<<2);
                if (x>=W || y>=H) continue;
                if constexpr(W==854) {
                    if (x==848) {
                        block<W,H,6,16>(src,dest,x,y);
                        continue;
                    }
                }
                if constexpr(H==540) {
                    if (y==528) {block<W,H,16,12>(src,dest,x,y);continue;}
                }
                if constexpr(H==1080) {
                    if (y==1072) {block<W,H,16,8>(src,dest,x,y);continue;}
                }
                if constexpr(H==360) {
                    if (y==352) {
                        block<W,H,16,8>(src,dest,x,y);
                        continue;
                    }
                }
                block<W,H,16,16>(src,dest,x,y);
            }
}
}
extern "C" void tile360(const uint8_t *source,uint8_t *dest) {
    tile<640,360>(source,dest);
}
extern "C" void tile480(const uint8_t *source,uint8_t *dest) {
    tile<854,480>(source,dest);
}
extern "C" void tile540(const uint8_t *s,uint8_t *d){tile<960,540>(s,d);}
extern "C" void tile720(const uint8_t *s,uint8_t *d){tile<1280,720>(s,d);}
extern "C" void tile1080(const uint8_t *s,uint8_t *d){tile<1920,1080>(s,d);}
