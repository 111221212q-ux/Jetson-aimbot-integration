#include <cassert>
#include <cstring>
#include <iostream>
#include <limits>
#include "io/pc_protocol.h"
#include "core/source_fresh.h"

int main(){
    using namespace pc_input;Header h;h.kind=Frame;h.width=width;h.height=height;h.raw_len=raw_size;
    h.desktop_width=2560;h.desktop_height=1440;h.sequence=7;h.capture_us=100;h.send_us=200;
    h.clock_offset_us=-12;h.aux1=6;h.aux2=std::numeric_limits<int64_t>::min();h.payload_len=4;h.codec=ZstdXor;
    auto bytes=pack(h);Header decoded;assert(unpack(bytes.data(),bytes.size(),decoded));
    assert(decoded.aux2==h.aux2&&decoded.clock_offset_us==-12&&decoded.sequence==7);
    assert(frame_shape(decoded,2560,1440,6,6,raw_size+65536));
    assert(!frame_shape(decoded,2560,1440,7,6,raw_size+65536));
    assert(!frame_shape(decoded,2560,1440,6,5,raw_size+65536));
    decoded.width=0;assert(!frame_shape(decoded,2560,1440,6,6,raw_size+65536));decoded=h;
    decoded.payload_len=0xffffffff;assert(!frame_shape(decoded,2560,1440,6,6,raw_size+65536));
    decoded=h;decoded.sequence=std::numeric_limits<uint64_t>::max();assert(!frame_shape(decoded,2560,1440,6,6,raw_size+65536));
    decoded=h;decoded.send_us=99;assert(!frame_shape(decoded,2560,1440,6,6,raw_size+65536));
    int64_t mapped;assert(mapped_capture(h,mapped)&&mapped==88);
    decoded=h;decoded.capture_us=std::numeric_limits<int64_t>::max();decoded.clock_offset_us=1;assert(!mapped_capture(decoded,mapped));
    decoded=h;decoded.capture_us=std::numeric_limits<int64_t>::min();decoded.clock_offset_us=-1;assert(!mapped_capture(decoded,mapped));
    bytes[0]='X';assert(!unpack(bytes.data(),bytes.size(),decoded));bytes=pack(h);bytes[6]=1;assert(!unpack(bytes.data(),bytes.size(),decoded));
    assert(!unpack(bytes.data(),bytes.size()-1,decoded));
    assert(source_fresh({},999,100));assert(source_fresh({3,101},3,100));
    assert(!source_fresh({3,100},3,100));assert(!source_fresh({3,101},4,100));
    Header resized=h;resized.version=2;resized.width=resized.height=416;
    resized.raw_len=416*416*3;resized.codec=ZstdFilter4;resized.aux1=932;resized.aux2=0;
    assert(frame_shape(resized,2560,1440,6,0,raw_size,416,932));
    assert(!frame_shape(resized,2560,1440,6,0,raw_size));
    resized.aux1=931;assert(!frame_shape(resized,2560,1440,6,0,raw_size,416,932));
    resized.aux1=932;resized.codec=ZstdXor;assert(!frame_shape(resized,2560,1440,6,0,raw_size,416,932));
    resized.codec=ZstdFilter4;resized.version=1;assert(!frame_shape(resized,2560,1440,6,0,raw_size,416,932));
    resized.aux1=416;assert(!frame_shape(resized,2560,1440,6,0,raw_size,416,416));
    resized.version=2;assert(frame_shape(resized,2560,1440,6,0,raw_size,416,416));
    assert(!frame_shape(resized,2560,1440,6,0,raw_size,416,932));
    resized.version=2;resized.width=resized.height=640;resized.raw_len=raw_size;resized.aux1=1280;
    assert(frame_shape(resized,2560,1440,6,0,raw_size,640,1280));
    assert(!frame_shape(resized,2560,1440,6,0,raw_size,640,640));
    resized.aux1=640;assert(!frame_shape(resized,2560,1440,6,0,raw_size,640,1280));
    std::cout<<"PC protocol shape/overflow/epoch/expiry checks passed\n";
}
