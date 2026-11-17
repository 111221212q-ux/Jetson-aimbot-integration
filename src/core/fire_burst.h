#pragma once

#include <algorithm>
#include <cstdint>
#include <random>

class FireBurst {
    // Round up one 60 Hz frame so down and up are visible to the game.
    static constexpr int64_t button_ms=(1000+59)/60;
    std::mt19937 random_{std::random_device{}()};
    int limit_=0,shots_=0;
    bool down_=false;
    int64_t release_at_=0,next_at_=0;

public:
    bool step(bool permitted,bool physical_left,bool accepted,int64_t now,int interval_ms,int recovery_ms,
              int min_shots=1,int max_shots=3){
        if(down_&&!accepted){
            down_=false;
            next_at_=std::max(next_at_,now+button_ms);
            if(shots_==limit_){
                limit_=shots_=0;
                next_at_=std::max(next_at_,now+recovery_ms);
            }
        }
        if(!permitted||physical_left){
            if(limit_)next_at_=std::max(next_at_,now+recovery_ms);
            limit_=shots_=0;
            down_=accepted;
            return false;
        }
        if(accepted){
            if(!limit_)return false;
            if(!down_){
                down_=true;
                ++shots_;
                release_at_=now+button_ms;
                next_at_=now+interval_ms;
            }
            return now<release_at_;
        }
        if(now<next_at_)return false;
        if(!limit_)limit_=std::uniform_int_distribution<int>(min_shots,max_shots)(random_);
        return true;
    }
};
