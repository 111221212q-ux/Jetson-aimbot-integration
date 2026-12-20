#pragma once

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <random>

class FireBurst {
    // Round up one 60 Hz frame so down and up are visible to the game.
    static constexpr int64_t button_ms=(1000+59)/60;
    std::mt19937 random_;
    int limit_=0,shots_=0;
    bool down_=false;
    int64_t release_at_=0,next_at_=0;
    float pace_drift_=1.0f;

    float skewed(float lo,float mode,float hi){
        const float u=std::uniform_real_distribution<float>(0.f,1.f)(random_);
        const float fc=(mode-lo)/std::max(hi-lo,1e-5f);
        if(u<fc)return lo+std::sqrt(u*(hi-lo)*(mode-lo));
        return hi-std::sqrt((1.f-u)*(hi-lo)*(hi-mode));
    }
    int64_t sample_hold_ms(int interval_ms,bool human_cadence){
        if(!human_cadence)return button_ms;
        // Right-skewed human click duration (mode ~48 ms, tail to 78 ms), strictly
        // bounded below interval_ms - 25 ms so single taps never double-fire.
        const float hi=float(std::max(int(button_ms),std::min(78,interval_ms-25)));
        const float lo=std::min(hi,34.f);
        const float mode=std::clamp(48.f,lo,hi);
        return int64_t(std::lround(skewed(lo,mode,hi)));
    }
    int64_t jitter_ms(int base_ms,bool human_cadence,float frac){
        if(!human_cadence||base_ms<=0)return base_ms;
        // Slowly drifting human rhythm + right-skewed per-shot jitter.
        pace_drift_=std::clamp(0.70f*pace_drift_+0.30f*std::uniform_real_distribution<float>(0.90f,1.12f)(random_),0.88f,1.15f);
        const float center=base_ms*pace_drift_;
        const float lo=std::max(1.f,center*(1.f-frac*0.85f));
        const float hi=std::max(lo+1.f,center*(1.f+frac*1.25f));
        return std::max<int64_t>(1,int64_t(std::lround(skewed(lo,center,hi))));
    }

public:
    explicit FireBurst(uint32_t seed=0):random_(seed?seed:std::random_device{}()){}

    bool step(bool permitted,bool physical_left,bool accepted,int64_t now,int interval_ms,int recovery_ms,
              int min_shots=1,int max_shots=3,bool human_cadence=false){
        if(down_&&!accepted){
            down_=false;
            next_at_=std::max(next_at_,now+button_ms);
            if(shots_==limit_){
                limit_=shots_=0;
                next_at_=std::max(next_at_,now+jitter_ms(recovery_ms,human_cadence,0.16f));
            }
        }
        if(!permitted||physical_left){
            if(limit_&&shots_>0)next_at_=std::max(next_at_,now+jitter_ms(recovery_ms,human_cadence,0.16f));
            limit_=shots_=0;
            down_=accepted;
            return false;
        }
        if(accepted){
            if(!limit_)return false;
            if(!down_){
                down_=true;
                ++shots_;
                const int64_t hold=sample_hold_ms(interval_ms,human_cadence);
                const int64_t step_gap=std::max(hold+button_ms,jitter_ms(interval_ms,human_cadence,0.16f));
                release_at_=now+hold;
                next_at_=now+step_gap;
            }
            return now<release_at_;
        }
        if(now<next_at_)return false;
        if(!limit_)limit_=std::uniform_int_distribution<int>(min_shots,max_shots)(random_);
        return true;
    }
};
