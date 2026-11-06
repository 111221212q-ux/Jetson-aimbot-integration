#include "core/jpeg_roi.h"
struct State { JpegRoiDecoder decoder;cv::Mat image; };
extern "C" void* roi_create(){return new State;}
extern "C" int roi_decode(void* state,const unsigned char* bytes,size_t size){
    auto& s=*static_cast<State*>(state);
    return s.decoder.decode(bytes,size,1920,1080,{640,220,640,640},s.image)?1:0;
}
extern "C" void roi_free(void* state){delete static_cast<State*>(state);}
