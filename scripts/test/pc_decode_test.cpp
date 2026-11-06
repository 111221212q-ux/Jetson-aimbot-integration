#include "io/pc_decode.h"
#include <cassert>
#include <iostream>
#include <random>
int main(){for(int size:{640,416}){PcStripeDecoder decoder(size);std::mt19937 rng(123);
    std::vector<uint8_t> raw(size*size*3),filtered(raw.size()),output(raw.size()),payload;
    for(int pattern=0;pattern<3;++pattern){
        for(auto&v:raw)v=pattern==0?0:pattern==1?255:uint8_t(rng());
        pc_filter_encode(raw.data(),filtered.data(),size,size);payload.assign(16,0);
        for(int i=0;i<4;++i){size_t stripe=raw.size()/4;std::vector<uint8_t> block(ZSTD_compressBound(stripe));
            size_t count=ZSTD_compress(block.data(),block.size(),filtered.data()+i*stripe,stripe,1);assert(!ZSTD_isError(count));
            pc_input::store(payload.data()+i*4,count,4);payload.insert(payload.end(),block.begin(),block.begin()+count);}
        assert(decoder.decode(payload.data(),payload.size(),output.data()));assert(raw==output);
        assert(!decoder.decode(payload.data(),payload.size()-1,output.data()));
        auto valid=payload;payload[0]=255;assert(!decoder.decode(payload.data(),payload.size(),output.data()));payload=valid;
        payload[16]^=0xff;assert(!decoder.decode(payload.data(),payload.size(),output.data()));
    }
    }std::cout<<"Parallel stripe decoder exactness/bounds/corruption checks passed\n";
}
