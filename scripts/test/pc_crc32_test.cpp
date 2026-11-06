#include <cassert>
#include <chrono>
#include <iostream>
#include <random>
#include <vector>
#include "io/pc_crc32.h"
int main(){
    const auto* known=reinterpret_cast<const uint8_t*>("123456789");
    assert(pc_crc32(known,9)==0xcbf43926u);assert(pc_crc32(known,0)==0);
    std::mt19937 random(73);std::vector<uint8_t> bytes(640*640*3+16);
    for(auto& b:bytes)b=uint8_t(random());
    for(size_t offset=0;offset<8;++offset)for(size_t size: {size_t(0),size_t(1),size_t(7),size_t(8),size_t(9),size_t(12345),size_t(640*640*3)})
        assert(pc_crc32(bytes.data()+offset,size)==uint32_t(crc32(0,bytes.data()+offset,size)));
    volatile uint32_t sink=0;
    for(int mode=0;mode<2;++mode){auto start=std::chrono::steady_clock::now();
        for(int i=0;i<100;++i)sink^=mode?pc_crc32(bytes.data(),640*640*3):uint32_t(crc32(0,bytes.data(),640*640*3));
        double ms=std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-start).count()/100;
        std::cout<<(mode?"selected_crc_ms=":"zlib_crc_ms=")<<ms<<"\n";
    }
    std::cout<<"CRC IEEE/random/unaligned/empty checks passed\n";
}
