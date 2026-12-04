// ============================================================================
//  trt.cu — trt.h 的实现: Logger 实例, BGR→RGB CHW 预处理 CUDA kernel
//    (float/half 双版, 与其启动封装同编译单元, 免 -rdc) 与 NMS。
// ============================================================================

#include "core/trt.h"

#include <map>

#include <cuda_fp16.h>

Logger gLogger;

__global__ void preprocessFloatKernel(const uint8_t* __restrict__ bgr,
                                      float* __restrict__ out, int total) {
    int idx = blockIdx.x * blockDim.x + threadIdx.x;
    if (idx >= total) return;
    const float sc = 1.0f / 255.0f;
    int i3 = idx * 3;
    out[idx]           = bgr[i3+2] * sc;
    out[total + idx]   = bgr[i3+1] * sc;
    out[2*total + idx] = bgr[i3]   * sc;
}
__global__ void preprocessHalfKernel(const uint8_t* __restrict__ bgr,
                                     __half* __restrict__ out, int total) {
    int idx = blockIdx.x * blockDim.x + threadIdx.x;
    if (idx >= total) return;
    const float sc = 1.0f / 255.0f;
    int i3 = idx * 3;
    out[idx]           = __float2half(bgr[i3+2] * sc);
    out[total + idx]   = __float2half(bgr[i3+1] * sc);
    out[2*total + idx] = __float2half(bgr[i3]   * sc);
}
void launchPreprocess(const uint8_t* d_bgr, void* d_out, int w, int h,
                      bool is_float, cudaStream_t stream) {
    int total = w * h;
    int threads = 256, blocks = (total + threads - 1) / threads;
    if (is_float)
        preprocessFloatKernel<<<blocks, threads, 0, stream>>>(d_bgr, (float*)d_out, total);
    else
        preprocessHalfKernel<<<blocks, threads, 0, stream>>>(d_bgr, (__half*)d_out, total);
}

__device__ __forceinline__ float clamp255f(float v) {
    return v < 0.0f ? 0.0f : (v > 255.0f ? 255.0f : v);
}
template<typename OutT>
__global__ void preprocessNv12Kernel(const uint8_t* __restrict__ nv12,
                                     OutT* __restrict__ out, int w, int h) {
    int idx = blockIdx.x * blockDim.x + threadIdx.x;
    int total = w * h;
    if (idx >= total) return;
    int row = idx / w, col = idx - row * w;
    float y = (float)nv12[idx];
    const uint8_t* uv = nv12 + total + (row >> 1) * w + (col & ~1);
    float u = (float)uv[0] - 128.0f;
    float v = (float)uv[1] - 128.0f;
    const float sc = 1.0f / 255.0f;
    float r = clamp255f(y + 1.402f * v) * sc;
    float g = clamp255f(y - 0.344136f * u - 0.714136f * v) * sc;
    float b = clamp255f(y + 1.772f * u) * sc;
    if constexpr (sizeof(OutT) == 4) {
        out[idx]           = r;
        out[total + idx]   = g;
        out[2*total + idx] = b;
    } else {
        out[idx]           = __float2half(r);
        out[total + idx]   = __float2half(g);
        out[2*total + idx] = __float2half(b);
    }
}
void launchPreprocessNv12(const uint8_t* d_nv12, void* d_out, int w, int h,
                          bool is_float, cudaStream_t stream) {
    int total = w * h;
    int threads = 256, blocks = (total + threads - 1) / threads;
    if (is_float)
        preprocessNv12Kernel<float><<<blocks, threads, 0, stream>>>(d_nv12, (float*)d_out, w, h);
    else
        preprocessNv12Kernel<__half><<<blocks, threads, 0, stream>>>(d_nv12, (__half*)d_out, w, h);
}
__global__ void nv12ToBgrKernel(const uint8_t* __restrict__ nv12,
                                uint8_t* __restrict__ bgr, int w, int h) {
    int idx = blockIdx.x * blockDim.x + threadIdx.x;
    int total = w * h;
    if (idx >= total) return;
    int row = idx / w, col = idx - row * w;
    float y = (float)nv12[idx];
    const uint8_t* uv = nv12 + total + (row >> 1) * w + (col & ~1);
    float u = (float)uv[0] - 128.0f;
    float v = (float)uv[1] - 128.0f;
    int i3 = idx * 3;
    bgr[i3]     = (uint8_t)(clamp255f(y + 1.772f * u) + 0.5f);
    bgr[i3 + 1] = (uint8_t)(clamp255f(y - 0.344136f * u - 0.714136f * v) + 0.5f);
    bgr[i3 + 2] = (uint8_t)(clamp255f(y + 1.402f * v) + 0.5f);
}
void launchNv12ToBgr(const uint8_t* d_nv12, uint8_t* d_bgr, int w, int h,
                     cudaStream_t stream) {
    int total = w * h;
    int threads = 256, blocks = (total + threads - 1) / threads;
    nv12ToBgrKernel<<<blocks, threads, 0, stream>>>(d_nv12, d_bgr, w, h);
}

static float iou(const Detection& a, const Detection& b) {
    float ax1=a.cx-a.w*.5f,ay1=a.cy-a.h*.5f,ax2=a.cx+a.w*.5f,ay2=a.cy+a.h*.5f;
    float bx1=b.cx-b.w*.5f,by1=b.cy-b.h*.5f,bx2=b.cx+b.w*.5f,by2=b.cy+b.h*.5f;
    float ix1=std::max(ax1,bx1),iy1=std::max(ay1,by1),ix2=std::min(ax2,bx2),iy2=std::min(ay2,by2);
    if (ix2<=ix1||iy2<=iy1) return 0;
    return (ix2-ix1)*(iy2-iy1)/(a.w*a.h+b.w*b.h-(ix2-ix1)*(iy2-iy1));
}
std::vector<Detection> nms(const std::vector<Detection>& dets, float thr) {
    std::vector<Detection> out;
    std::map<int,std::vector<Detection>> per;
    for (auto& d:dets) per[d.class_id].push_back(d);
    for (auto& [cls,ds]:per) {
        std::sort(ds.begin(),ds.end(),[](auto&a,auto&b){return a.conf>b.conf;});
        std::vector<bool> sup(ds.size(),false);
        for (size_t i=0;i<ds.size();++i) { if (sup[i]) continue; out.push_back(ds[i]);
            for (size_t j=i+1;j<ds.size();++j) if (!sup[j]&&iou(ds[i],ds[j])>thr) sup[j]=true; } }
    return out;
}
