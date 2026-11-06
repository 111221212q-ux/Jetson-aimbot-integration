#pragma once
#include <cstdint>
// Reversible predictor compiled by the native C++ compiler for NEON support.
void pc_filter_encode(const uint8_t* source,uint8_t* filtered,int width=640,int rows=640);
void pc_filter_decode(const uint8_t* filtered,uint8_t* source,int rows=640,int width=640);
