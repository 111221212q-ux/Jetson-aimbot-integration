#pragma once
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <zlib.h>
#if defined(__aarch64__)
#include <sys/auxv.h>
#include <asm/hwcap.h>
// ARMv8 CRC instructions implement the same IEEE polynomial as zlib. Runtime
// capability selection preserves a portable fallback on other CPU families.
__attribute__((target("+crc"))) inline uint32_t pc_crc32_arm(const uint8_t* data,size_t size){
    uint32_t crc=~uint32_t(0);
    while(size>=8){uint64_t word;std::memcpy(&word,data,8);
        __asm__("crc32x %w0, %w0, %x1" : "+r"(crc) : "r"(word));data+=8;size-=8;}
    while(size--){uint32_t byte=*data++;
        __asm__("crc32b %w0, %w0, %w1" : "+r"(crc) : "r"(byte));}
    return ~crc;
}
#endif
inline uint32_t pc_crc32(const uint8_t* data,size_t size){
#if defined(__aarch64__)
    static const bool hardware=(getauxval(AT_HWCAP)&HWCAP_CRC32)!=0;
    if(hardware)return pc_crc32_arm(data,size);
#endif
    return uint32_t(crc32(0,data,size));
}
