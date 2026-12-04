#pragma once
#include <cuda_runtime_api.h>
#include <iostream>

// Only fixed device/pinned-output addresses belong in the graph. The caller
// keeps each variable cv::Mat host-input copy outside this execution boundary.
class TrtGraph {
    cudaGraph_t graph_=nullptr;
    cudaGraphExec_t executable_=nullptr;
    bool attempted_=false;
public:
    ~TrtGraph(){close();}
    bool active()const{return executable_!=nullptr;}
    template<class Body> bool run(cudaStream_t stream,bool enabled,Body body){
        if(enabled&&!attempted_){
            attempted_=true;
            // Flush TensorRT's deferred state before stream capture.
            bool warm=body();cudaError_t synchronized=cudaStreamSynchronize(stream);
            if(warm&&synchronized==cudaSuccess&&cudaStreamBeginCapture(stream,cudaStreamCaptureModeThreadLocal)==cudaSuccess){
                bool captured=body();cudaGraph_t candidate=nullptr;
                cudaError_t ended=cudaStreamEndCapture(stream,&candidate);
                if(captured&&ended==cudaSuccess&&candidate){
                    graph_=candidate;
                    if(cudaGraphInstantiate(&executable_,graph_,nullptr,nullptr,0)!=cudaSuccess){
                        executable_=nullptr;cudaGraphDestroy(graph_);graph_=nullptr;
                    }
                }else if(candidate)cudaGraphDestroy(candidate);
            }
            if(active())std::cout<<"[CUDA GRAPH] fixed-buffer inference enabled\n";
            else{cudaGetLastError();std::cout<<"[CUDA GRAPH] direct enqueue fallback\n";}
        }
        if(active())return cudaGraphLaunch(executable_,stream)==cudaSuccess;
        return body();
    }
    void close(){
        if(executable_){cudaGraphExecDestroy(executable_);executable_=nullptr;}
        if(graph_){cudaGraphDestroy(graph_);graph_=nullptr;}
    }
    void reset(){close();attempted_=false;}
};
