#pragma once

#include <algorithm>
#include <atomic>
#include <cmath>
#include <sstream>
#include <stdexcept>
#include <string>

struct BallisticResult {
    float distance_m=0,lift_px=0;
};

struct BallisticConfig {
    float velocity_mps=0,zero_m=0,distance_m=0,body_px=0,vfov_deg=0,scale=1;
    bool enabled() const {return velocity_mps>0;}
    static BallisticConfig parse(const std::string& text){
        std::istringstream in(text);BallisticConfig c;std::string extra;
        if(!(in>>c.velocity_mps>>c.zero_m>>c.distance_m>>c.body_px>>c.vfov_deg>>c.scale)||in>>extra||
           !(c.velocity_mps>=100&&c.velocity_mps<=2000&&c.zero_m>=0&&c.zero_m<=2000&&
             c.distance_m>=1&&c.distance_m<=2000&&c.body_px>=0&&c.body_px<=2160&&
             c.vfov_deg>=1&&c.vfov_deg<=179&&c.scale>=0&&c.scale<=5))
            throw std::invalid_argument("Invalid sniper ballistics parameters");
        return c;
    }
    BallisticResult predict(float observed_body_px,int frame_height) const {
        if(!enabled()||frame_height<=0||(body_px>0&&!(observed_body_px>0)))return {};
        const double distance=body_px>0?double(distance_m)*body_px/observed_body_px:distance_m;
        if(!(distance>=1&&distance<=2000))return {};
        constexpr double gravity=9.80665; // Standard gravity in m/s², adjusted by the operator's scale.
        constexpr double radians_per_degree=3.14159265358979323846/180.0;
        const double focal=frame_height/(2*std::tan(vfov_deg*radians_per_degree/2));
        // Constant speed and small angles: vertical drop divided by distance gives the hold angle.
        const double angle=gravity*scale*std::max(0.0,distance-zero_m)/(2*velocity_mps*velocity_mps);
        const double lift=focal*angle;
        if(!(lift>=0&&lift<frame_height*.5))return {};
        return {float(distance),float(lift)};
    }
};

// Low two bits select the weapon slot. Higher bits distinguish frames crossing any slot change.
inline std::atomic<uint64_t> g_ballistic_selection{0};

class SniperAdsGate {
    int slot_=-1;
    bool held_=false;
    int64_t pressed_us_=0;
public:
    bool ready(int slot,int delay_ms,bool ads,int64_t now_us){
        if(delay_ms<0||!ads){held_=false;return delay_ms<0;}
        if(!held_||slot_!=slot){slot_=slot;held_=true;pressed_us_=now_us;}
        return now_us-pressed_us_>=int64_t(delay_ms)*1000;
    }
};
