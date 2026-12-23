// Frame-local, no source image, encoder state or lookahead.
// The builder copies the byte-pinned previous integer seam and detail kernels.
#include "frozen.hpp"
namespace {
constexpr int GROUP=4;
// Inspect the two sides of a four-pixel boundary segment, before applying
// the correction. Normal and tangential gradients exclude the seam step.
template<int N,int T> inline bool mild(const B *p,int rule,int threshold){
    int texture=0, gap=0, edge=0, along=0;
    for (int j=0;j<GROUP;++j,p+=T) {
        const int left=p[-N], right=p[0], delta=right-left;
        gap+=std::abs(delta);
        edge+=delta;
        texture+=std::abs(right-p[N])+std::abs(left-p[-2*N]);
        if(j) along+=std::abs(left-p[-N-T])+std::abs(right-p[-T]);
    }
    switch (rule) {
        case 0:return texture>=threshold*GROUP;
        case 1:return gap>=threshold*GROUP;
        case 2:return texture+along>=threshold*GROUP;
        case 3:return std::abs(edge)>=threshold*GROUP;
        case 4:return along>=threshold*GROUP;
        case 5:return gap>=threshold*GROUP && texture+along>=8*GROUP;
        case 6:return texture+along>=threshold*GROUP && gap>=8*GROUP;
        case 7:return texture+along<threshold*GROUP;
        default:return false;
    }
}

template<int N,int T> inline int segment(B* p,int rule,int threshold) {
    const bool light=mild<N,T>(p,rule,threshold);
    if(light) for(int i=0;i<GROUP;i++)adjust<N,4>(p+i*T,28,12,1);
    else      for(int i=0;i<GROUP;i++)adjust<N,4>(p+i*T,34,14,6);
    return light;
}
}
extern "C" int apply_region(const B *src,B *dst,B *scratch,int rule,int threshold){
    if(!src||!dst||!scratch||src==dst||src==scratch||dst==scratch||rule<0||rule>7||threshold<0||threshold>2048)return -1;
    std::memcpy(scratch,src,L);
    std::memcpy(dst+L,src+L,L/2);
    int light=0;
    for(int y=0;y<H;y+=GROUP)
        for(int x=16;x<=W-4;x+=16)
            light+=segment<1,W>(scratch+y*W+x,rule,threshold);
    for(int y=16;y<=H-4;y+=16){
        int x=0;
        for(;x<=W-GROUP;x+=GROUP)
            light+=segment<W,1>(scratch+y*W+x,rule,threshold);
        // At 854 pixels the last group contains two samples. Use the
        // same rule with a replicated pair, before filtering either one.
        B tail[16];
        for(int r=-2;r<2;r++)
            for(int i=0;i<4;i++)tail[4*(r+2)+i]=scratch[(y+r)*W+x+(i/2)];
        const bool light_tail=mild<4,1>(tail+8,rule,threshold);
        light+=light_tail;
        for(;x<W;x++)adjust<W,4>(scratch+y*W+x,light_tail?28:34,light_tail?12:14,light_tail?1:6);
    }
    for(int p=0;p<2;p++)chroma48<W/2,H/2>(dst+L+p*L/4);
    detail<W,H,1>(scratch,dst,12,20);
    return light;
}
