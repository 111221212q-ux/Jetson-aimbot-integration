#include "io/pc_filter.h"
#include <cstdint>
#if defined(__aarch64__)
#include <arm_neon.h>
#endif
#if defined(__x86_64__) && (defined(__GNUC__) || defined(__clang__))
#include <tmmintrin.h>
// Runtime dispatch retains the scalar path on CPUs without SSSE3. Each vector
// deinterleaves16 BGR pixels and applies exactly the same modulo256 predictor.
__attribute__((target("ssse3")))
static void encode_ssse3(const uint8_t* source,uint8_t* filtered,int width,int rows){
    const __m128i b0=_mm_setr_epi8(0,3,6,9,12,15,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1);
    const __m128i b1=_mm_setr_epi8(-1,-1,-1,-1,-1,-1,2,5,8,11,14,-1,-1,-1,-1,-1);
    const __m128i b2=_mm_setr_epi8(-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,1,4,7,10,13);
    const __m128i g0=_mm_setr_epi8(1,4,7,10,13,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1);
    const __m128i g1=_mm_setr_epi8(-1,-1,-1,-1,-1,0,3,6,9,12,15,-1,-1,-1,-1,-1);
    const __m128i g2=_mm_setr_epi8(-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,2,5,8,11,14);
    const __m128i r0=_mm_setr_epi8(2,5,8,11,14,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1);
    const __m128i r1=_mm_setr_epi8(-1,-1,-1,-1,-1,1,4,7,10,13,-1,-1,-1,-1,-1,-1);
    const __m128i r2=_mm_setr_epi8(-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,0,3,6,9,12,15);
    for(int y=0;y<rows;++y){const uint8_t* in=source+y*width*3;uint8_t* out=filtered+y*width*3;
        __m128i previous[3]={_mm_setzero_si128(),_mm_setzero_si128(),_mm_setzero_si128()};
        for(int x=0;x<width;x+=16){
            const auto a=_mm_loadu_si128(reinterpret_cast<const __m128i*>(in+x*3));
            const auto b=_mm_loadu_si128(reinterpret_cast<const __m128i*>(in+x*3+16));
            const auto c=_mm_loadu_si128(reinterpret_cast<const __m128i*>(in+x*3+32));
            auto blue=_mm_or_si128(_mm_or_si128(_mm_shuffle_epi8(a,b0),_mm_shuffle_epi8(b,b1)),_mm_shuffle_epi8(c,b2));
            auto green=_mm_or_si128(_mm_or_si128(_mm_shuffle_epi8(a,g0),_mm_shuffle_epi8(b,g1)),_mm_shuffle_epi8(c,g2));
            auto red=_mm_or_si128(_mm_or_si128(_mm_shuffle_epi8(a,r0),_mm_shuffle_epi8(b,r1)),_mm_shuffle_epi8(c,r2));
            __m128i values[3]={_mm_sub_epi8(blue,green),green,_mm_sub_epi8(red,green)};
            for(int channel=0;channel<3;++channel){
                auto left=_mm_alignr_epi8(values[channel],previous[channel],15);
                _mm_storeu_si128(reinterpret_cast<__m128i*>(out+channel*width+x),_mm_sub_epi8(values[channel],left));
                previous[channel]=values[channel];
            }
        }
    }
}
#endif

// Reversible G, B-G, R-G channel decorrelation and horizontal byte differences.
// Rows are planar B-G/G/R-G, each negotiated-width bytes. All arithmetic is modulo256.
void pc_filter_encode(const uint8_t* source,uint8_t* filtered,int width,int rows){
#if defined(__x86_64__) && (defined(__GNUC__) || defined(__clang__))
    if(width%16==0&&__builtin_cpu_supports("ssse3")){encode_ssse3(source,filtered,width,rows);return;}
#endif
    for(int y=0;y<rows;++y){
        const auto* row=source+y*width*3;auto* out=filtered+y*width*3;
        for(int c=0;c<3;++c){uint8_t previous=0;
            for(int x=0;x<width;++x){uint8_t v=c==1?row[x*3+1]:uint8_t(row[x*3+c]-row[x*3+1]);
                out[c*width+x]=uint8_t(v-previous);previous=v;}
        }
    }
}
void pc_filter_decode(const uint8_t* filtered,uint8_t* source,int rows,int width){
    for(int y=0;y<rows;++y){const auto* in=filtered+y*width*3;auto* row=source+y*width*3;
#if defined(__aarch64__)
        uint8_t carry[3]={};const uint8x16_t zero=vdupq_n_u8(0);
        for(int x=0;x<width;x+=16){uint8x16x3_t result;
            for(int c=0;c<3;++c){auto v=vld1q_u8(in+c*width+x);
                v=vaddq_u8(v,vextq_u8(zero,v,15));v=vaddq_u8(v,vextq_u8(zero,v,14));
                v=vaddq_u8(v,vextq_u8(zero,v,12));v=vaddq_u8(v,vextq_u8(zero,v,8));
                v=vaddq_u8(v,vdupq_n_u8(carry[c]));carry[c]=vgetq_lane_u8(v,15);result.val[c]=v;
            }
            result.val[0]=vaddq_u8(result.val[0],result.val[1]);result.val[2]=vaddq_u8(result.val[2],result.val[1]);
            vst3q_u8(row+x*3,result);
        }
#else
        uint8_t value[3]={};for(int x=0;x<width;++x){
            for(int c=0;c<3;++c)value[c]=uint8_t(value[c]+in[c*width+x]);
            row[x*3]=uint8_t(value[0]+value[1]);row[x*3+1]=value[1];row[x*3+2]=uint8_t(value[2]+value[1]);
        }
#endif
    }
}
