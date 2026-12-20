#pragma once
#include <algorithm>
#include <cmath>
#include <cstdint>

#include "core/ballistics.h"

// Operator preferences, independent of aim-law gains. Confidence/inset are
// conservative starting preferences, not a measured game accuracy guarantee.
struct AutoFireConfig {
    bool enabled=false,observe_only=true,allow_ai=false;
    float min_confidence=.7f,inset=.1f,body_scale=1;
    int confirm_frames=2;
    bool hip_enabled=true;
};
struct FireDetection {
    uint64_t sequence=0;
    float cx=0,cy=0,w=0,h=0,aim_x=0,aim_y=0,confidence=0;
    float sigma_x=0,sigma_y=0;
    bool enemy=false,ai=false,body=false,continuous_hip=false,velocity_trusted=false;
    uint64_t ballistic_selection=0;
    uint64_t cs2_faction=0;
    bool ballistic_enabled=false;
    float ballistic_distance_m=0,ballistic_lift=0;
    float tracking_height_px=0,tracking_lead_ms=0,tracking_lead=0;
    float reticle_x=0,reticle_y=0;
};
struct FireFrame {
    FireDetection box;
    uint64_t epoch=0;
    bool valid=false,armed=false,continuous_hip=false,ballistic_ready=true,ads_ready=true,velocity_trusted=false;
    double age_ms=0,period_ms=20;
    float shift_x=0,shift_y=0;
    float observed_shift_x=0,observed_shift_y=0;
    float reference_x=0,reference_y=0;
};
enum class FireReason { Disabled,Disarmed,AdsSettling,CrouchSettling,NoTarget,Stale,Class,Confidence,BallisticRange,Alignment,Confirming,Ready,BurstPause };
inline const char* fire_reason(FireReason r){
    switch(r){
        case FireReason::Disabled:return "disabled";case FireReason::Disarmed:return "disarmed";
        case FireReason::AdsSettling:return "ads_settling";
        case FireReason::CrouchSettling:return "crouch_settling";
        case FireReason::NoTarget:return "no_target";case FireReason::Stale:return "stale";
        case FireReason::Class:return "class";case FireReason::Confidence:return "confidence";
        case FireReason::BallisticRange:return "ballistic_range";
        case FireReason::Alignment:return "alignment";case FireReason::Confirming:return "confirming";
        case FireReason::Ready:return "ready";
        case FireReason::BurstPause:return "burst_pause";
    }return "disabled";
}
struct FireDecision { bool would_fire=false,press=false; FireReason reason=FireReason::Disabled; };
class AutoFire {
    uint64_t sequence_=0,epoch_=0;
    int consecutive_=0;
    bool seen_=false,continuous_hip_=false;
public:
    FireDecision step(const AutoFireConfig& c,const FireFrame& f){
        const bool fresh=!seen_||f.epoch!=epoch_||f.box.sequence!=sequence_;
        const bool contiguous=seen_&&f.epoch==epoch_&&f.box.sequence==sequence_+1;
        if(f.epoch!=epoch_||f.continuous_hip!=continuous_hip_)consecutive_=0;
        continuous_hip_=f.continuous_hip;
        if(fresh){sequence_=f.box.sequence;epoch_=f.epoch;seen_=true;}
        auto reject=[&](FireReason r){consecutive_=0;return FireDecision{false,false,r};};
        if(c.confirm_frames<1||c.confirm_frames>10||!std::isfinite(c.min_confidence)||
           c.min_confidence<0||c.min_confidence>1||!std::isfinite(c.inset)||c.inset< -1||c.inset>.45f||
           !std::isfinite(c.body_scale)||c.body_scale<.1f||c.body_scale>4)
            return reject(FireReason::Disabled);
        if(!c.enabled)return reject(FireReason::Disabled);
        if(!f.armed||(f.continuous_hip&&!c.hip_enabled))return reject(FireReason::Disarmed);
        if(!f.ads_ready)return reject(FireReason::AdsSettling);
        if(!f.valid||f.box.sequence==0||f.box.continuous_hip!=f.continuous_hip)
            return reject(FireReason::NoTarget);
        // Two capture periods bound post-publication age; no aim keep-alive.
        if(!std::isfinite(f.age_ms)||!std::isfinite(f.period_ms)||f.period_ms<=0||
           f.age_ms<0||f.age_ms>=2*f.period_ms)return reject(FireReason::Stale);
        if(!f.box.enemy&&!(c.allow_ai&&f.box.ai))return reject(FireReason::Class);
        if(!std::isfinite(f.box.confidence)||f.box.confidence<c.min_confidence)return reject(FireReason::Confidence);
        if(!f.ballistic_ready)return reject(FireReason::BallisticRange);
        const auto& b=f.box;
        // 2-sigma uncertainty guard balances far-target responsiveness against
        // detection jitter; signed inset and body_scale adjust the window.
        constexpr float sigma_guard=2.0f;
        const float scale=b.body?c.body_scale:1.f,extent=1-2*c.inset;
        float hx=b.w*.5f*extent*scale-sigma_guard*b.sigma_x,hy=b.h*.5f*extent*scale-sigma_guard*b.sigma_y;
        float bx=b.w*.5f*std::max(1.f,extent)*scale-sigma_guard*b.sigma_x;
        float by=b.h*.5f*std::max(1.f,extent)*scale-sigma_guard*b.sigma_y;
        if(!std::isfinite(hx)||!std::isfinite(hy)||hx<=0||hy<=0||
           !std::isfinite(b.cx)||!std::isfinite(b.cy)||!std::isfinite(b.aim_x)||!std::isfinite(b.aim_y)||
           !std::isfinite(f.shift_x)||!std::isfinite(f.shift_y)||
           !std::isfinite(f.observed_shift_x)||!std::isfinite(f.observed_shift_y)||b.sigma_x<0||b.sigma_y<0||
           std::fabs(b.aim_x-b.cx)>b.w*.5f||std::fabs(b.aim_y-b.cy)>b.h*.5f)
            return reject(FireReason::Alignment);
        auto inside_x=[&](float dx){
            dx-=f.reference_x;
            return std::fabs(b.aim_x+dx)<=hx&&std::fabs(b.cx+dx)<=bx;
        };
        auto inside_y=[&](float dy){
            dy-=f.reference_y;
            return std::fabs(b.aim_y+dy)<=hy&&std::fabs(b.cy+dy)<=by;
        };
        // Moving targets shift across the capture latency window; when horizontal
        // velocity is confirmed steady, trust Smith-predicted shift_x while still
        // enforcing observed+predicted dual check on Y (protecting against crouch/jump).
        if(!inside_y(f.observed_shift_y)||!inside_y(f.shift_y)||
           (!f.velocity_trusted&&!inside_x(f.observed_shift_x))||!inside_x(f.shift_x))
            return reject(FireReason::Alignment);
        // One-frame preference can react on a control tick using the latest
        // eligible observation plus accepted camera motion; no second-image wait.
        if(c.confirm_frames==1)consecutive_=1;
        else if(fresh)consecutive_=contiguous?std::min(consecutive_+1,c.confirm_frames):1;
        if(consecutive_<c.confirm_frames)return {false,false,FireReason::Confirming};
        return {true,!c.observe_only,FireReason::Ready};
    }
};
inline uint16_t fire_buttons(uint16_t physical,bool press){return physical|(press?uint16_t(1):uint16_t(0));}
class HidButtonState {
    uint8_t desired_=0,accepted_=0;
    bool auto_desired_=false,auto_accepted_=false;
public:
    void request(uint8_t buttons,bool automatic){desired_=buttons;auto_desired_=automatic&&(buttons&1);}
    uint8_t desired()const{return desired_;}
    uint8_t accepted()const{return accepted_;}
    bool automatic_accepted()const{return auto_accepted_;}
    void written(bool success){if(success){accepted_=desired_;auto_accepted_=auto_desired_;}}
};
