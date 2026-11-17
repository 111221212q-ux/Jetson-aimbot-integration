#pragma once

#include <algorithm>
#include <chrono>
#include <cmath>
#include <fstream>
#include <memory>
#include <opencv2/core.hpp>

#include "core/trt.h"

struct ReticleSample {
    float x=0,y=0,confidence=0;
    bool found=false;
};

class ReticleModel {
    static constexpr int side=128, area=side*side;
    // The heatmap is produced only around the optical center.
    static constexpr int x_limit=10, y_limit=44;
    static constexpr int output_left=side/2-x_limit-1, output_top=side/2-y_limit-1;
    static constexpr int output_width=2*x_limit+3, output_height=2*y_limit+3;
    // Two confident peaks license weak observations within three 30 Hz frames
    // of the last confident peak. The 6-pixel wire gate limits optic motion.
    static constexpr auto confirmation_window=std::chrono::milliseconds(100);
    static constexpr int confirmation_radius=6;
    static constexpr float weak_confidence=.25f;
    static constexpr const char* input="crop";
    static constexpr const char* output="heatmap";
    std::unique_ptr<nvinfer1::ICudaEngine,TRTDestroy> engine_;
    std::unique_ptr<nvinfer1::IExecutionContext,TRTDestroy> context_;
    float *host_input_=nullptr, *host_output_=nullptr;
    void *device_input_=nullptr, *device_output_=nullptr;
    float threshold_=0;
    bool ready_=false;
    std::chrono::steady_clock::time_point last_strong_{};
    int strong_x_=0,strong_y_=0;
    bool confirmed_=false;

    bool tensor_matches(const char* name,nvinfer1::TensorIOMode mode,int channels) const {
        const auto shape=engine_->getTensorShape(name);
        return engine_->getTensorIOMode(name)==mode&&
            engine_->getTensorDataType(name)==nvinfer1::DataType::kFLOAT&&
            engine_->getTensorFormat(name)==nvinfer1::TensorFormat::kLINEAR&&
            shape.nbDims==4&&shape.d[0]==1&&shape.d[1]==channels&&shape.d[2]==side&&shape.d[3]==side;
    }

    float heatmap_at(int x,int y) const {
        return host_output_[(y-output_top)*output_width+x-output_left];
    }

    bool has_red_core(const cv::Mat& frame,int px,int py) const {
        int red_pixels=0;
        float peak_excess=0,peak_red=0;
        const int left=frame.cols/2-side/2,top=frame.rows/2-side/2;
        for(int y=py-1;y<=py+1;++y){
            const auto* row=frame.ptr<cv::Vec3b>(top+y)+left;
            for(int x=px-1;x<=px+1;++x){
                const float red=row[x][2]*(1.f/255);
                const float green=row[x][1]*(1.f/255);
                const float excess=red-green;
                red_pixels+=excess>=35.f/255;
                peak_excess=std::max(peak_excess,excess);
                peak_red=std::max(peak_red,red);
            }
        }
        return red_pixels>=6&&peak_excess>=75.f/255&&peak_red>=135.f/255;
    }

    bool infer(cudaStream_t stream){
        const auto* source=static_cast<const float*>(device_output_)+output_top*side+output_left;
        return context_->enqueueV3(stream)&&
            cudaMemcpy2DAsync(host_output_,output_width*sizeof(float),source,side*sizeof(float),
                              output_width*sizeof(float),output_height,cudaMemcpyDeviceToHost,stream)==cudaSuccess;
    }

public:
    ~ReticleModel(){
        context_.reset();
        if(device_output_)cudaFree(device_output_);
        if(device_input_)cudaFree(device_input_);
        if(host_output_)cudaFreeHost(host_output_);
        if(host_input_)cudaFreeHost(host_input_);
    }
    ReticleModel()=default;
    ReticleModel(const ReticleModel&)=delete;
    ReticleModel& operator=(const ReticleModel&)=delete;
    bool open(nvinfer1::IRuntime& runtime,const std::string& path,float threshold,bool device_frame){
        std::ifstream file(path,std::ios::binary|std::ios::ate);
        if(!file||file.tellg()<=0)return false;
        std::vector<char> bytes(size_t(file.tellg()));
        file.seekg(0);
        if(!file.read(bytes.data(),bytes.size()))return false;
        engine_.reset(runtime.deserializeCudaEngine(bytes.data(),bytes.size()));
        if(!engine_||engine_->getNbIOTensors()!=2||
           !tensor_matches(input,nvinfer1::TensorIOMode::kINPUT,3)||
           !tensor_matches(output,nvinfer1::TensorIOMode::kOUTPUT,1))return false;
        context_.reset(engine_->createExecutionContext());
        threshold_=threshold;
        ready_=context_&&
            (device_frame||cudaMallocHost(reinterpret_cast<void**>(&host_input_),3*area*sizeof(float))==cudaSuccess)&&
            cudaMallocHost(reinterpret_cast<void**>(&host_output_),output_width*output_height*sizeof(float))==cudaSuccess&&
            cudaMalloc(&device_input_,3*area*sizeof(float))==cudaSuccess&&
            cudaMalloc(&device_output_,area*sizeof(float))==cudaSuccess&&
            context_->setTensorAddress(input,device_input_)&&context_->setTensorAddress(output,device_output_);
        return ready_;
    }

    bool enqueue(const cv::Mat& frame,cudaStream_t stream){
        if(!ready_||!host_input_||frame.type()!=CV_8UC3||frame.cols<side||frame.rows<side)return false;
        const int left=frame.cols/2-side/2, top=frame.rows/2-side/2;
        for(int y=0;y<side;++y){
            const auto* row=frame.ptr<cv::Vec3b>(top+y)+left;
            for(int x=0;x<side;++x){
                const int i=y*side+x;
                host_input_[i]=row[x][0]*(1.f/255);
                host_input_[area+i]=row[x][1]*(1.f/255);
                host_input_[2*area+i]=row[x][2]*(1.f/255);
            }
        }
        return cudaMemcpyAsync(device_input_,host_input_,3*area*sizeof(float),cudaMemcpyHostToDevice,stream)==cudaSuccess&&
            infer(stream);
    }

    bool enqueue_device(const uint8_t* bgr,int width,int height,cudaStream_t stream){
        if(!ready_||width<side||height<side)return false;
        const auto* center=bgr+3*((height/2-side/2)*width+width/2-side/2);
        preprocess_device(center,width,static_cast<float*>(device_input_),stream);
        return infer(stream);
    }

    void reset_confirmation(){
        last_strong_={};
        confirmed_=false;
    }

    ReticleSample measure(const cv::Mat& frame,std::chrono::steady_clock::time_point observed_at) {
        const int center=side/2;
        int px=center,py=center;
        float confidence=0;
        for(int y=center-y_limit;y<=center+y_limit;++y){
            for(int x=center-x_limit;x<=center+x_limit;++x){
                const float value=heatmap_at(x,y);
                if(!std::isfinite(value)||value<0||value>1)return {};
                if(value>confidence){confidence=value;px=x;py=y;}
            }
        }
        if(observed_at<last_strong_)reset_confirmation();
        const int dx_strong=px-strong_x_,dy_strong=py-strong_y_;
        const bool recent=last_strong_!=std::chrono::steady_clock::time_point{}&&
                          observed_at-last_strong_<=confirmation_window;
        if(confidence>=threshold_){
            confirmed_=recent&&dx_strong*dx_strong+dy_strong*dy_strong<=confirmation_radius*confirmation_radius;
            last_strong_=observed_at;
            strong_x_=px;
            strong_y_=py;
        }else if(!recent||!confirmed_||confidence<weak_confidence||
                 std::abs(dx_strong)>confirmation_radius||std::abs(dy_strong)>confirmation_radius||
                 !has_red_core(frame,px,py)){
            return {0,0,confidence,false};
        }
        float floor=confidence;
        for(int y=-1;y<=1;++y){
            for(int x=-1;x<=1;++x){
                const float value=heatmap_at(px+x,py+y);
                if(!std::isfinite(value)||value<0||value>1)return {};
                floor=std::min(floor,value);
            }
        }
        float dx=0,dy=0,total=0;
        for(int y=-1;y<=1;++y){
            for(int x=-1;x<=1;++x){
                const float weight=heatmap_at(px+x,py+y)-floor;
                dx+=weight*x;dy+=weight*y;total+=weight;
            }
        }
        // Convert from pixel indices to the detector's pixel-edge geometry.
        return {px-center+.5f+(total>0?dx/total:0),py-center+.5f+(total>0?dy/total:0),
                confidence,true};
    }
private:
    static void preprocess_device(const uint8_t* center,int width,float* output,cudaStream_t stream);
};

static __global__ void reticle_bgr_to_planar(const uint8_t* crop,int input_width,float* output){
    constexpr int side=128,area=side*side;
    const int index=blockIdx.x*blockDim.x+threadIdx.x;
    const auto* pixel=crop+3*((index/side)*input_width+index%side);
    output[index]=pixel[0]*(1.f/255);
    output[area+index]=pixel[1]*(1.f/255);
    output[2*area+index]=pixel[2]*(1.f/255);
}

inline void ReticleModel::preprocess_device(const uint8_t* center,int width,float* output,cudaStream_t stream){
    constexpr int threads=256;
    static_assert(area%threads==0);
    reticle_bgr_to_planar<<<area/threads,threads,0,stream>>>(center,width,output);
}
