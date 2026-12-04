#pragma once
#include <array>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <limits>

// NPC1 network-order96-byte header; scripts/pc_protocol.py is its peer.
namespace pc_input {
constexpr size_t header_size=96;
constexpr uint32_t width=640,height=640,raw_size=width*height*3;
inline bool geometry(uint32_t wire,uint32_t crop){return (wire==640&&(crop==640||crop==1280))||(wire==416&&(crop==416||crop==932));}
inline uint16_t version_for(uint32_t wire,uint32_t crop){return wire==width&&crop==width?1:2;}
enum Kind:uint16_t {Ping=1,Pong,Hello,Frame,Ack,Status};
enum Codec:uint32_t {Raw=0,Zstd=1,ZstdXor=2,ZstdFilter=3,ZstdFilter4=4,RawNv12=5};
constexpr uint32_t decoded_flag=1,published_flag=2;
struct Header {
    uint16_t kind=0;
    uint16_t version=1;
    uint32_t payload_len=0,raw_len=0;
    uint64_t sequence=0;
    int64_t capture_us=0,send_us=0,clock_offset_us=0,aux1=0,aux2=0;
    uint32_t width=0,height=0,desktop_width=0,desktop_height=0;
    uint32_t crc=0,codec=0,uncertainty_us=0,flags=0;
};
inline uint64_t load(const uint8_t* p,size_t n){
    uint64_t v=0;for(size_t i=0;i<n;++i)v=(v<<8)|p[i];return v;
}
inline void store(uint8_t* p,uint64_t v,size_t n){
    for(size_t i=0;i<n;++i){p[n-i-1]=uint8_t(v);v>>=8;}
}
inline int64_t signed_load(const uint8_t* p){
    uint64_t u=load(p,8);int64_t result;std::memcpy(&result,&u,8);return result;
}
inline std::array<uint8_t,header_size> pack(const Header& h){
    std::array<uint8_t,header_size> b{};std::memcpy(b.data(),"NPC1",4);
    store(b.data()+4,h.kind,2);store(b.data()+6,h.version,2);
    store(b.data()+8,h.payload_len,4);store(b.data()+12,h.raw_len,4);
    store(b.data()+16,h.sequence,8);
    const int64_t q[]={h.capture_us,h.send_us,h.clock_offset_us,h.aux1,h.aux2};
    for(int i=0;i<5;++i)store(b.data()+24+i*8,uint64_t(q[i]),8);
    const uint32_t u[]={h.width,h.height,h.desktop_width,h.desktop_height,h.crc,h.codec,h.uncertainty_us,h.flags};
    for(int i=0;i<8;++i)store(b.data()+64+i*4,u[i],4);
    return b;
}
inline bool unpack(const uint8_t* b,size_t size,Header& h){
    if(size!=header_size||std::memcmp(b,"NPC1",4)||(load(b+6,2)!=1&&load(b+6,2)!=2))return false;
    h.version=uint16_t(load(b+6,2));
    h.kind=uint16_t(load(b+4,2));h.payload_len=uint32_t(load(b+8,4));
    h.raw_len=uint32_t(load(b+12,4));h.sequence=load(b+16,8);
    h.capture_us=signed_load(b+24);h.send_us=signed_load(b+32);
    h.clock_offset_us=signed_load(b+40);h.aux1=signed_load(b+48);h.aux2=signed_load(b+56);
    h.width=uint32_t(load(b+64,4));h.height=uint32_t(load(b+68,4));
    h.desktop_width=uint32_t(load(b+72,4));h.desktop_height=uint32_t(load(b+76,4));
    h.crc=uint32_t(load(b+80,4));h.codec=uint32_t(load(b+84,4));
    h.uncertainty_us=uint32_t(load(b+88,4));h.flags=uint32_t(load(b+92,4));
    return h.kind>=Ping&&h.kind<=Status;
}
inline bool frame_shape(const Header& h,uint32_t desktop_w,uint32_t desktop_h,
                        uint64_t previous,uint64_t base,size_t payload_bound,
                        uint32_t wire=640,uint32_t crop=640){
    const size_t expected_raw=(h.codec==RawNv12)?(size_t(wire)*wire*3/2):(size_t(wire)*wire*3);
    return geometry(wire,crop)&&h.version==version_for(wire,crop)&&
        (h.version==1||(h.aux1==crop&&h.aux2==0&&h.codec!=ZstdXor))&&
        h.kind==Frame&&h.width==wire&&h.height==wire&&h.raw_len==expected_raw&&
        h.desktop_width==desktop_w&&h.desktop_height==desktop_h&&h.sequence>previous&&
        h.sequence<=uint64_t(std::numeric_limits<int64_t>::max())&&
        h.capture_us>0&&h.send_us>=h.capture_us&&h.payload_len>0&&h.payload_len<=payload_bound&&h.codec<=RawNv12&&
        ((h.codec!=Raw&&h.codec!=RawNv12)||h.payload_len==expected_raw)&&
        (h.codec!=ZstdXor||(base>0&&h.aux1>0&&uint64_t(h.aux1)==base));
}
inline bool mapped_capture(const Header& h,int64_t& result){
    // Check addition without signed overflow on malformed timestamps.
    if((h.clock_offset_us>0&&h.capture_us>std::numeric_limits<int64_t>::max()-h.clock_offset_us)||
       (h.clock_offset_us<0&&h.capture_us<std::numeric_limits<int64_t>::min()-h.clock_offset_us))return false;
    result=h.capture_us+h.clock_offset_us;return result>0;
}
}
