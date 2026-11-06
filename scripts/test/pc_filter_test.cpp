#include "io/pc_filter.h"
#include <cassert>
#include <iostream>
#include <vector>
#include <random>
int main(){for(int size:{640,416}){std::vector<uint8_t> raw(size*size*3),filtered(raw.size()),decoded(raw.size());std::mt19937 generator(123);
    for(int pattern=0;pattern<4;++pattern){for(size_t i=0;i<raw.size();++i)raw[i]=pattern==0?0:pattern==1?255:pattern==2?uint8_t(i):uint8_t(generator());
        pc_filter_encode(raw.data(),filtered.data(),size,size);pc_filter_decode(filtered.data(),decoded.data(),size,size);assert(raw==decoded);}
    }std::cout<<"Reversible color/row filter roundtrip passed\n";
}
