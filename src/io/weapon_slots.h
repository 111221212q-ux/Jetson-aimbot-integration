#pragma once

#include <chrono>

class WeaponSlotSelection {
    using Clock=std::chrono::steady_clock;
    static constexpr auto secondary_duration=std::chrono::seconds(20);
    int primary_, active_;
    bool held_=false;
    bool wait_release_=false;
    Clock::time_point secondary_until_=Clock::time_point::min();
public:
    explicit WeaponSlotSelection(int primary=0):primary_(primary),active_(primary){}
    bool update(bool down,bool trigger_allowed,Clock::time_point now){
        if(down&&!held_&&trigger_allowed)secondary_until_=now+secondary_duration;
        held_=down;
        const int slot=now<secondary_until_?2:primary_;
        if(slot==active_)return false;
        active_=slot;wait_release_=true;return true;
    }
    int active() const {return active_;}
    bool waiting(bool firing){
        if(!firing)wait_release_=false;
        return wait_release_;
    }
};
