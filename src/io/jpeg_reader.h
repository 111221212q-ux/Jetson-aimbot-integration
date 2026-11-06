#pragma once
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <mutex>
#include <string>
#include <thread>
#include <opencv2/videoio.hpp>
#include "core/jpeg_roi.h"

// Decode overlaps inference, with one latest completed frame and no FIFO backlog.
// Each published Mat owns its storage until the consumer releases it.
class JpegRoiReader {
    std::atomic<bool>& running_;
    double max_age_ms_;
    std::atomic<bool> stopping_{false};
    std::atomic<uint64_t> dropped_{0};
    cv::VideoCapture capture_;
    std::thread worker_;
    mutable std::mutex mutex_;
    std::condition_variable ready_;
    cv::Mat latest_;
    uint64_t sequence_=0,consumed_=0;
    bool finished_=false,failed_=false;
    std::string error_;
    double decode_ms_=0;
    std::chrono::steady_clock::time_point decoded_at_;
public:
    JpegRoiReader(std::atomic<bool>& running,double max_age_ms):running_(running),max_age_ms_(max_age_ms){}
    ~JpegRoiReader(){close();}
    bool open(const std::string& pipeline,int width,int height,cv::Rect roi){
        // One-second read bound permits shutdown even if the camera stops.
        if(!capture_.open(pipeline,cv::CAP_GSTREAMER,
              {cv::CAP_PROP_OPEN_TIMEOUT_MSEC,3000,cv::CAP_PROP_READ_TIMEOUT_MSEC,1000}))return false;
        worker_=std::thread([this,width,height,roi]{
            JpegRoiDecoder decoder;
            int failures=0;
            std::string failure;
            try{
                while(running_.load()&&!stopping_.load()){
                    cv::Mat bytes,decoded;
                    if(!capture_.read(bytes)){
                        if(++failures>30){failure="camera read failed";break;}
                        continue;
                    }
                    auto begin=std::chrono::steady_clock::now();
                    if(bytes.type()!=CV_8UC1||bytes.rows!=1||
                       !decoder.decode(bytes.data,bytes.total(),width,height,roi,decoded)){
                        if(++failures>30){failure=decoder.error();if(failure.empty())failure="unsupported compressed frame";break;}
                        continue;
                    }
                    failures=0;
                    auto end=std::chrono::steady_clock::now();
                    {
                        std::lock_guard<std::mutex> lock(mutex_);
                        if(sequence_>consumed_)++dropped_;
                        latest_=std::move(decoded);++sequence_;
                        decode_ms_=std::chrono::duration<double,std::milli>(end-begin).count();
                        decoded_at_=end;
                    }
                    ready_.notify_one();
                }
            }catch(const std::exception& e){failure=e.what();}
            {
                std::lock_guard<std::mutex> lock(mutex_);
                finished_=true;failed_=!failure.empty();error_=failure;
            }
            ready_.notify_all();
        });
        return true;
    }
    bool read(cv::Mat& image,double& decode_ms,double& queue_ms){
        std::unique_lock<std::mutex> lock(mutex_);
        ready_.wait_for(lock,std::chrono::seconds(1),[this]{return sequence_>consumed_||finished_||stopping_.load();});
        if(sequence_<=consumed_||failed_||finished_||stopping_.load())return false;
        consumed_=sequence_;
        queue_ms=std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-decoded_at_).count();
        if(queue_ms>max_age_ms_)return false;
        image=latest_;decode_ms=decode_ms_;
        return true;
    }
    bool failed()const{std::lock_guard<std::mutex> lock(mutex_);return failed_;}
    std::string error()const{std::lock_guard<std::mutex> lock(mutex_);return error_;}
    uint64_t dropped()const{return dropped_.load();}
    void close(){
        stopping_=true;ready_.notify_all();
        if(worker_.joinable())worker_.join();
        capture_.release();
    }
};
