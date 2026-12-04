#include "io/pc_filter.h"
#include <cstdint>
#if defined(__x86_64__) && (defined(__GNUC__) || defined(__clang__))
#include <tmmintrin.h>

__attribute__((target("ssse3")))
static void bgra_to_bgr_ssse3(const uint8_t* source,int row_pitch,uint8_t* target,int size,int swap_rb){
    const __m128i mask=swap_rb
        ?_mm_setr_epi8(2,1,0, 6,5,4, 10,9,8, 14,13,12, -1,-1,-1,-1)
        :_mm_setr_epi8(0,1,2, 4,5,6, 8,9,10, 12,13,14, -1,-1,-1,-1);
    const int c0=swap_rb?2:0, c2=swap_rb?0:2;
    const int vec_end=size>=6?size-5:0;
    for(int y=0;y<size;++y){
        const uint8_t* in=source+size_t(y)*size_t(row_pitch);
        uint8_t* out=target+size_t(y)*size_t(size)*3;
        int x=0;
        for(;x<vec_end;x+=4){
            __m128i px=_mm_loadu_si128(reinterpret_cast<const __m128i*>(in+x*4));
            _mm_storeu_si128(reinterpret_cast<__m128i*>(out+x*3),_mm_shuffle_epi8(px,mask));
        }
        for(;x<size;++x){
            out[x*3]=in[x*4+c0];
            out[x*3+1]=in[x*4+1];
            out[x*3+2]=in[x*4+c2];
        }
    }
}
#endif

extern "C" __declspec(dllexport) void encode(const uint8_t* source,uint8_t* target){pc_filter_encode(source,target);}
extern "C" __declspec(dllexport) void encode_size(const uint8_t* source,uint8_t* target,int size){pc_filter_encode(source,target,size,size);}

extern "C" __declspec(dllexport) void bgra_to_bgr(const uint8_t* source,int row_pitch,uint8_t* target,int size,int swap_rb){
#if defined(__x86_64__) && (defined(__GNUC__) || defined(__clang__))
    if(__builtin_cpu_supports("ssse3")){bgra_to_bgr_ssse3(source,row_pitch,target,size,swap_rb);return;}
#endif
    const int c0=swap_rb?2:0;
    const int c2=swap_rb?0:2;
    for(int y=0;y<size;++y){
        const uint8_t* in=source+size_t(y)*size_t(row_pitch);
        uint8_t* out=target+size_t(y)*size_t(size)*3;
        for(int x=0;x<size;++x){
            out[x*3]=in[x*4+c0];
            out[x*3+1]=in[x*4+1];
            out[x*3+2]=in[x*4+c2];
        }
    }
}

static inline uint8_t clamp_u8(int v){return uint8_t(v<0?0:(v>255?255:v));}

// Full-range BT.601 BGRA/RGBA -> NV12 (planar Y + interleaved UV, 1.5 bytes/pixel).
extern "C" __declspec(dllexport) void bgra_to_nv12(const uint8_t* __restrict__ source,int row_pitch,uint8_t* __restrict__ target,int size,int swap_rb){
    const int ir=swap_rb?0:2;
    const int ib=swap_rb?2:0;
    uint8_t* __restrict__ y_plane=target;
    uint8_t* __restrict__ uv_plane=target+size_t(size)*size_t(size);
    for(int y=0;y<size;y+=2){
        const uint8_t* __restrict__ r0=source+size_t(y)*size_t(row_pitch);
        const uint8_t* __restrict__ r1=source+size_t(y+1)*size_t(row_pitch);
        uint8_t* __restrict__ y0=y_plane+size_t(y)*size_t(size);
        uint8_t* __restrict__ y1=y_plane+size_t(y+1)*size_t(size);
        uint8_t* __restrict__ uv=uv_plane+size_t(y>>1)*size_t(size);
        for(int x=0;x<size;x+=2){
            const int x4=x<<2;
            const int b00=r0[x4+ib], g00=r0[x4+1], red00=r0[x4+ir];
            const int b01=r0[x4+4+ib], g01=r0[x4+5], red01=r0[x4+4+ir];
            const int b10=r1[x4+ib], g10=r1[x4+1], red10=r1[x4+ir];
            const int b11=r1[x4+4+ib], g11=r1[x4+5], red11=r1[x4+4+ir];
            y0[x]  =uint8_t((77*red00+150*g00+29*b00+128)>>8);
            y0[x+1]=uint8_t((77*red01+150*g01+29*b01+128)>>8);
            y1[x]  =uint8_t((77*red10+150*g10+29*b10+128)>>8);
            y1[x+1]=uint8_t((77*red11+150*g11+29*b11+128)>>8);
            const int rs=(red00+red01+red10+red11+2)>>2;
            const int gs=(g00+g01+g10+g11+2)>>2;
            const int bs=(b00+b01+b10+b11+2)>>2;
            uv[x]  =clamp_u8(((-43*rs-85*gs+128*bs+128)>>8)+128);
            uv[x+1]=clamp_u8(((128*rs-107*gs-21*bs+128)>>8)+128);
        }
    }
}
