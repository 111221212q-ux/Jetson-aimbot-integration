#include "io/pc_filter.h"
extern "C" __declspec(dllexport) void encode(const uint8_t* source,uint8_t* target){pc_filter_encode(source,target);}
extern "C" __declspec(dllexport) void encode_size(const uint8_t* source,uint8_t* target,int size){pc_filter_encode(source,target,size,size);}
