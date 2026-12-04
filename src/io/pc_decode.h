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

// Four independently compressed stripes preserve exact pixels and can decode
// as soon as their bytes arrive, while the receiver reads the remaining stripes.
class PcStripeDecoder {
    const int width_,rows_;
    const size_t stripe_size;
    struct Job {
        const uint8_t* input=nullptr;
        size_t bytes=0;
        uint8_t* output=nullptr;
        bool pending=false,valid=false;
    };
    std::array<Job,4> jobs_;
    std::array<std::condition_variable,4> ready_;
    std::array<std::thread,4> workers_;
    std::mutex mutex_;
    std::condition_variable complete_;
    int remaining_=0;
    bool stopping_=false;

    template<class Acquire>
    bool decode_stripes(const uint8_t* header,size_t body_size,uint8_t* output,Acquire acquire){
        std::array<size_t,4> lengths;
        size_t total=0;
        for(size_t i=0;i<lengths.size();++i){
            const size_t count=pc_input::load(header+i*4,4);
            if(!count||count>ZSTD_compressBound(stripe_size)||count>body_size-total)return false;
            lengths[i]=count;
            total+=count;
        }
        if(total!=body_size)return false;

        size_t offset=0;
        for(size_t i=0;i<lengths.size();++i){
            const auto* input=acquire(offset,lengths[i]);
            if(!input)break;
            {
                std::lock_guard<std::mutex> lock(mutex_);
                jobs_[i]={input,lengths[i],output+i*stripe_size,true,false};
                ++remaining_;
            }
            ready_[i].notify_one();
            offset+=lengths[i];
        }
        // A partial read must still drain scheduled work before its buffers expire.
        std::unique_lock<std::mutex> lock(mutex_);
        complete_.wait(lock,[&]{return !remaining_;});
        if(offset!=body_size)return false;
        for(const auto& job:jobs_)if(!job.valid)return false;
        return true;
    }
public:
    explicit PcStripeDecoder(int size=640):width_(size),rows_(size/4),stripe_size(size_t(size)*size*3/4){
        if(size!=640&&size!=416)throw std::invalid_argument("Unsupported stripe geometry");
        for(size_t i=0;i<4;++i)workers_[i]=std::thread([this,i]{
            auto* context=ZSTD_createDCtx();std::vector<uint8_t> filtered(stripe_size);
            if(context)ZSTD_DCtx_setParameter(context,ZSTD_d_windowLogMax,19);
            for(;;){
                Job job;
                {
                    std::unique_lock<std::mutex> lock(mutex_);
                    ready_[i].wait(lock,[&]{return stopping_||jobs_[i].pending;});
                    if(stopping_)break;
                    job=jobs_[i];
                    jobs_[i].pending=false;
                }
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
        {std::lock_guard<std::mutex> lock(mutex_);stopping_=true;}
        for(auto& ready:ready_)ready.notify_one();
        for(auto&worker:workers_)if(worker.joinable())worker.join();
    }
    bool decode(const uint8_t* payload,size_t bytes,uint8_t* output){
        if(bytes<16)return false;
        return decode_stripes(payload,bytes-16,output,
            [payload](size_t offset,size_t){return payload+16+offset;});
    }
    template<class Read>
    bool read_decode(size_t bytes,uint8_t* output,Read read){
        std::array<uint8_t,16> header;
        if(bytes<header.size()||!read(header.data(),header.size()))return false;
        std::vector<uint8_t> body(bytes-header.size());
        return decode_stripes(header.data(),body.size(),output,
            [&](size_t offset,size_t length)->const uint8_t*{
                auto* input=body.data()+offset;
                return read(input,length)?input:nullptr;
            });
    }
};
