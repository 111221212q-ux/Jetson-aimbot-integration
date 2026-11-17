#pragma once
#include <algorithm>
#include <mutex>

#include "core/source_fresh.h"

struct FlashObservation {
    uint64_t sequence=0;
    SourceStamp source;
    int64_t published_us=0;
    float enemy_height_px=0;
};

inline std::mutex g_flash_observation_mutex;
inline FlashObservation g_flash_observation;

class AutoFlash {
    // Hold through a 30 Hz input-sampling frame, independent of detection FPS.
    static constexpr int64_t press_us=(1'000'000+30-1)/30;
    uint64_t sequence_=0,epoch_=0;
    int64_t release_us_=0;
    int absent_frames_=0,confirmed_frames_=0;
    bool latched_=false;
public:
    bool step(const FlashObservation& obs,int64_t now_us,uint64_t source_epoch,
              float nominal_period_ms,int threshold_px,int confirm_frames,bool permitted,bool armed){
        if(!permitted){*this=AutoFlash{};return false;}
        if(now_us<release_us_)return true;
        if(!armed){*this=AutoFlash{};return false;}
        const auto age=now_us-obs.published_us;
        if(!obs.sequence||age<0||age>=2000*source_period(obs.source,nominal_period_ms)||
           !source_fresh(obs.source,source_epoch,now_us)){
            sequence_=0;absent_frames_=confirmed_frames_=0;
            return false;
        }
        const bool visible=obs.enemy_height_px>threshold_px;
        if(obs.sequence!=sequence_||obs.source.epoch!=epoch_){
            const bool consecutive=sequence_&&obs.sequence==sequence_+1&&obs.source.epoch==epoch_;
            sequence_=obs.sequence;epoch_=obs.source.epoch;
            if(visible){
                absent_frames_=0;
                confirmed_frames_=consecutive?std::min(confirmed_frames_+1,confirm_frames):1;
            }else{
                confirmed_frames_=0;
                // Two clear frames keep a single missed detection from rearming.
                absent_frames_=consecutive&&absent_frames_>0?2:1;
                if(absent_frames_==2)latched_=false;
            }
        }
        if(!visible||confirmed_frames_<confirm_frames||latched_)return false;
        latched_=true;
        release_us_=now_us+press_us;
        return true;
    }
};
