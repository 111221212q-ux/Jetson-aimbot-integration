#include "core/trt.h"
#include "io/trt_graph.h"
#include <opencv2/opencv.hpp>
#include <chrono>
#include <fstream>
#include <memory>
#include <numeric>
#include <iomanip>
#include <cstring>

int main(int argc,char**argv){
    if(argc!=4)return 2;
    std::ifstream file(argv[1],std::ios::binary);std::vector<char> data((std::istreambuf_iterator<char>(file)),{});
    std::unique_ptr<nvinfer1::IRuntime,TRTDestroy> runtime(nvinfer1::createInferRuntime(gLogger));
    std::unique_ptr<nvinfer1::ICudaEngine,TRTDestroy> engine(runtime->deserializeCudaEngine(data.data(),data.size()));
    if(!engine)return 3;
    std::unique_ptr<nvinfer1::IExecutionContext,TRTDestroy> context(engine->createExecutionContext());
    std::string input,output;for(int i=0;i<engine->getNbIOTensors();++i){auto n=engine->getIOTensorName(i);
        (engine->getTensorIOMode(n)==nvinfer1::TensorIOMode::kINPUT?input:output)=n;}
    auto shape=engine->getTensorShape(input.c_str());if(shape.nbDims!=4||shape.d[2]!=640||shape.d[3]!=640)return 4;
    size_t ib=volume(shape)*elemSize(engine->getTensorDataType(input.c_str()));
    size_t ob=volume(engine->getTensorShape(output.c_str()))*elemSize(engine->getTensorDataType(output.c_str()));
    void *di,*dout,*db,*host;CHECK_CUDA(cudaMalloc(&di,ib));CHECK_CUDA(cudaMalloc(&dout,ob));
    CHECK_CUDA(cudaMalloc(&db,640*640*3));CHECK_CUDA(cudaHostAlloc(&host,ob,cudaHostAllocDefault));
    context->setTensorAddress(input.c_str(),di);context->setTensorAddress(output.c_str(),dout);
    cudaStream_t stream;CHECK_CUDA(cudaStreamCreate(&stream));
    std::vector<cv::Mat> images;for(int i=2;i<4;++i){auto full=cv::imread(argv[i]);if(full.cols<640||full.rows<640)return 5;
        images.push_back(full(cv::Rect((full.cols-640)/2,(full.rows-640)/2,640,640)).clone());}
    auto body=[&]{launchPreprocess((uint8_t*)db,di,640,640,engine->getTensorDataType(input.c_str())==nvinfer1::DataType::kFLOAT,stream);
        if(!context->enqueueV3(stream))return false;
        return cudaMemcpyAsync(host,dout,ob,cudaMemcpyDeviceToHost,stream)==cudaSuccess;};
    std::vector<std::vector<uint8_t>> reference;
    for(auto&im:images){CHECK_CUDA(cudaMemcpyAsync(db,im.data,640*640*3,cudaMemcpyHostToDevice,stream));
        for(int i=0;i<20;++i)if(!body())return 6;CHECK_CUDA(cudaStreamSynchronize(stream));
        reference.emplace_back((uint8_t*)host,(uint8_t*)host+ob);}
    TrtGraph graph;bool exact=true;std::vector<double> timings[2];
    for(int mode=0;mode<2;++mode){
        for(int i=0;i<180;++i){auto start=std::chrono::steady_clock::now();int frame=i%2;
            CHECK_CUDA(cudaMemcpyAsync(db,images[frame].data,640*640*3,cudaMemcpyHostToDevice,stream));
            if(!graph.run(stream,mode==1,body))return 7;CHECK_CUDA(cudaStreamSynchronize(stream));
            if(std::memcmp(host,reference[frame].data(),ob))exact=false;
            if(i>=30)timings[mode].push_back(std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-start).count());
        }
    }
    std::cout<<std::setprecision(6)<<"{\"bit_exact\":"<<(exact?"true":"false")<<",\"graph_active\":"<<(graph.active()?"true":"false");
    for(int mode=0;mode<2;++mode){auto&t=timings[mode];std::sort(t.begin(),t.end());
        std::cout<<",\""<<(mode?"graph":"direct")<<"_ms_p50\":"<<t[t.size()/2]<<",\""<<(mode?"graph":"direct")<<"_ms_p95\":"<<t[size_t(.95*(t.size()-1))];}
    std::cout<<"}\n";
    graph.close();cudaStreamDestroy(stream);cudaFreeHost(host);cudaFree(di);cudaFree(dout);cudaFree(db);return exact?0:8;
}
