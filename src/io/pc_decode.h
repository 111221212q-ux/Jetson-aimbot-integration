#pragma once
#include <array>
#include <condition_variable>
#include <mutex>
#include <stdexcept>
#include <thread>
#include <vector>
#include <zstd.h>
#include "io/pc_filter.h"
#include "io/pc_protocol.h"

// Four equal negotiated-height stripes use bounded zstd contexts and preserve
// exact pixels. Persistent workers overlap decode on the Nano's idle CPU cores.
class PcStripeDecoder {
    const int width_,rows_;
    const size_t stripe_size;
    struct Job {const uint8_t* input=nullptr;size_t bytes=0;uint8_t* output=nullptr;bool valid=false;};
    std::array<Job,4> jobs_;
    std::array<std::thread,4> workers_;
    std::mutex mutex_;std::condition_variable changed_,complete_;
    uint64_t generation_=0;int remaining_=0;bool stopping_=false;
public:
    explicit PcStripeDecoder(int size=640):width_(size),rows_(size/4),stripe_size(size_t(size)*size*3/4){
        if(size!=640&&size!=416)throw std::invalid_argument("Unsupported stripe geometry");
        for(size_t i=0;i<4;++i)workers_[i]=std::thread([this,i]{
            auto* context=ZSTD_createDCtx();std::vector<uint8_t> filtered(stripe_size);
            if(context)ZSTD_DCtx_setParameter(context,ZSTD_d_windowLogMax,19);
            uint64_t seen=0;
            while(true){Job job;
                {std::unique_lock<std::mutex> lock(mutex_);changed_.wait(lock,[&]{return stopping_||generation_!=seen;});
                    if(stopping_)break;seen=generation_;job=jobs_[i];}
                bool valid=context&&ZSTD_getFrameContentSize(job.input,job.bytes)==stripe_size;
                if(valid){size_t size=ZSTD_decompressDCtx(context,filtered.data(),stripe_size,job.input,job.bytes);
                    valid=!ZSTD_isError(size)&&size==stripe_size;
                    if(valid)pc_filter_decode(filtered.data(),job.output,rows_,width_);}
                {std::lock_guard<std::mutex> lock(mutex_);jobs_[i].valid=valid;if(!--remaining_)complete_.notify_one();}
            }
            ZSTD_freeDCtx(context);
        });
    }
    ~PcStripeDecoder(){
        {std::lock_guard<std::mutex> lock(mutex_);stopping_=true;}changed_.notify_all();
        for(auto&worker:workers_)if(worker.joinable())worker.join();
    }
    bool decode(const uint8_t* payload,size_t bytes,uint8_t* output){
        if(bytes<16)return false;size_t offset=16;
        std::unique_lock<std::mutex> lock(mutex_);
        for(size_t i=0;i<4;++i){size_t count=pc_input::load(payload+i*4,4);
            if(!count||count>ZSTD_compressBound(stripe_size)||count>bytes-offset)return false;
            jobs_[i]={payload+offset,count,output+i*stripe_size,false};offset+=count;
        }
        if(offset!=bytes)return false;
        remaining_=4;++generation_;changed_.notify_all();complete_.wait(lock,[&]{return !remaining_;});
        for(const auto&job:jobs_)if(!job.valid)return false;return true;
    }
};
