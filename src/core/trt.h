// ============================================================================
//  trt.h — TensorRT 推理辅助: Logger 与 CUDA 错误检查, 模型输入预处理
//    (BGR→RGB CHW, float/half 双版 CUDA kernel, 见 trt.cu), 输出张量布局解析
//    与 NMS。
// ============================================================================

#pragma once

#include <algorithm>
#include <cstddef>
#include <cmath>
#include <cstdlib>
#include <iostream>
#include <vector>

#include <NvInfer.h>
#include <cuda_runtime_api.h>

class Logger : public nvinfer1::ILogger {
public:
    void log(Severity sev, const char* msg) noexcept override {
        if (sev <= Severity::kWARNING) std::cout << "[TensorRT]: " << msg << "\n";
    }
};
extern Logger gLogger;
struct TRTDestroy { template<class T> void operator()(T* p) const { delete p; } };
#define CHECK_CUDA(call) do {                                         \
    cudaError_t e = (call);                                           \
    if (e != cudaSuccess) {                                           \
        std::cerr << "CUDA Error: " << cudaGetErrorString(e)          \
                  << " at " << __FILE__ << ":" << __LINE__ << "\n";   \
        std::exit(EXIT_FAILURE);                                      \
    }                                                                 \
} while (0)

inline size_t elemSize(nvinfer1::DataType dt) {
    switch (dt) {
        case nvinfer1::DataType::kFLOAT: return 4; case nvinfer1::DataType::kHALF: return 2;
        case nvinfer1::DataType::kINT8: return 1;  case nvinfer1::DataType::kINT32: return 4;
        case nvinfer1::DataType::kBOOL: return 1;  default: return 0;
    }
}
inline size_t volume(const nvinfer1::Dims& d) {
    size_t v=1; for (int i=0;i<d.nbDims;++i) v*=d.d[i]; return v;
}
inline bool hasDynamicDim(const nvinfer1::Dims& d) {
    for (int i=0;i<d.nbDims;++i) if (d.d[i]<0) return true; return false;
}

struct OutputLayout { int attrs=0,num=0; bool attrs_first=true; };
inline bool parseOutputLayout(const nvinfer1::Dims& d, OutputLayout& l) {
    if (d.nbDims==3 && d.d[0]==1) { int a=d.d[1],b=d.d[2];
        l.attrs=std::min(a,b); l.num=std::max(a,b); l.attrs_first=(a<=b); return true; }
    if (d.nbDims==2) { int a=d.d[0],b=d.d[1];
        l.attrs=std::min(a,b); l.num=std::max(a,b); l.attrs_first=(a<=b); return true; }
    return false;
}
inline float outVal(const float* o, const OutputLayout& l, int a, int i) {
    return l.attrs_first ? o[a*l.num+i] : o[i*l.attrs+a];
}
struct Detection { float cx,cy,w,h,conf; int class_id; };
inline bool targetClassAllowed(int cls,const std::vector<int>& targets,
                               const std::vector<int>& ads_only,bool ads){
    return std::find(targets.begin(),targets.end(),cls)!=targets.end()&&
           (ads||std::find(ads_only.begin(),ads_only.end(),cls)==ads_only.end());
}
// End-to-end rows are xyxy, probability, integer class ID. Class count comes
// from the profile, since the six output fields do not encode that count.
inline bool decodeEndToEnd(const float* o,const OutputLayout& l,int i,
                          int classes,float threshold,Detection& d) {
    float v[6];
    for(int a=0;a<6;++a){v[a]=outVal(o,l,a,i);if(!std::isfinite(v[a]))return false;}
    if(v[4]<threshold||v[4]>1||v[5]<0||v[5]>=classes||std::trunc(v[5])!=v[5]||
       v[2]<=v[0]||v[3]<=v[1])return false;
    d={(v[0]+v[2])*.5f,(v[1]+v[3])*.5f,v[2]-v[0],v[3]-v[1],v[4],int(v[5])};
    return std::isfinite(d.cx)&&std::isfinite(d.cy)&&std::isfinite(d.w)&&std::isfinite(d.h);
}
// Apply fixed pixels after mapping detections to capture-source coordinates.
// A small box keeps the aim point on its own body part rather than below it.
inline float aim_point_y(const Detection& d,float percent,float pixel_shift=0,float min_height=0) {
    // Zero shift at/below min_height, full shift at twice that size. The ramp
    // avoids a discontinuous aim jump when box size crosses the threshold.
    const float scale=min_height>0?std::clamp((d.h-min_height)/min_height,0.0f,1.0f):1.0f;
    return std::clamp(d.cy+d.h*(.5f-percent/100.0f)+pixel_shift*scale,
                      d.cy-d.h*.5f,d.cy+d.h*.5f);
}
std::vector<Detection> nms(const std::vector<Detection>& dets, float thr);

// BGR (HWC) → RGB CHW 归一化预处理; is_float 选 float/half 输出布局
void launchPreprocess(const uint8_t* d_bgr, void* d_out, int w, int h,
                      bool is_float, cudaStream_t stream);
// Full-range BT.601 NV12 → RGB CHW 归一化预处理
void launchPreprocessNv12(const uint8_t* d_nv12, void* d_out, int w, int h,
                          bool is_float, cudaStream_t stream);
// Full-range BT.601 NV12 → BGR (HWC) on GPU (used when reticle model requires BGR)
void launchNv12ToBgr(const uint8_t* d_nv12, uint8_t* d_bgr, int w, int h,
                     cudaStream_t stream);
