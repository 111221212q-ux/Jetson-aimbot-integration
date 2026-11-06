#include <algorithm>
#include <iostream>
#include <random>
#include "core/auto_fire.h"
#ifdef FIRE_BASELINE_HEADER
#define AutoFireConfig BaselineConfig
#define FireDetection BaselineDetection
#define FireFrame BaselineFrame
#define FireReason BaselineReason
#define fire_reason baseline_reason
#define FireDecision BaselineDecision
#define AutoFire BaselineFire
#define fire_buttons baseline_buttons
#define HidButtonState BaselineButtons
#include FIRE_BASELINE_HEADER
#undef AutoFireConfig
#undef FireDetection
#undef FireFrame
#undef FireReason
#undef fire_reason
#undef FireDecision
#undef AutoFire
#undef fire_buttons
#undef HidButtonState
#else
#error A frozen baseline header is required
#endif

// Stationary-target acquisition fixture, not a game latency benchmark. The
// camera moves 30 source pixels at20ms; capture arrives80ms behind the view.
// Believed ledger horizon and source sensitivity vary independently, with the
// same observations/drop sequence for the frozen and updated gate.
int main(){
    int cases=0,misses=0,false_press_ticks=0,nominal_old=-1,nominal_new=-1;
    double sum_old=0,sum_new=0;int worst_old=0,worst_new=0;
    auto camera=[](int t){return t>=20?30.f:0.f;};
    for(float size:{12.f,20.f,40.f})for(int belief:{60,80,100})
    for(float ratio:{.7f,1.f,1.3f})for(float drop:{0.f,.12f})for(int seed:{1,2,3}){
        ++cases;AutoFire updated;BaselineFire baseline;
        AutoFireConfig config;config.enabled=true;config.observe_only=false;config.inset=.05f;config.confirm_frames=1;
        BaselineConfig old_config;old_config.enabled=true;old_config.observe_only=false;old_config.inset=.05f;
        std::mt19937 rng(seed);std::uniform_real_distribution<float> uniform(0,1);
        int first_old=-1,first_new=-1;
        for(int t=0;t<=400;t+=20){
            bool found=uniform(rng)>=drop;
            float raw=30-camera(t-80),comp=(camera(t)-camera(t-belief))*ratio;
            FireFrame f;BaselineFrame old;
            f.valid=old.valid=found;f.armed=old.armed=true;f.epoch=old.epoch=1;
            f.box.sequence=old.box.sequence=uint64_t(t/20+1);
            f.box.cx=f.box.aim_x=old.box.cx=old.box.aim_x=raw;
            f.box.w=f.box.h=old.box.w=old.box.h=size;
            f.box.confidence=old.box.confidence=.9f;f.box.enemy=old.box.enemy=true;
            f.box.sigma_x=f.box.sigma_y=old.box.sigma_x=old.box.sigma_y=.5f;
            f.shift_x=old.shift_x=-comp;f.observed_shift_x=-comp;
            auto a=baseline.step(old_config,old);auto b=updated.step(config,f);
            if(a.press&&first_old<0)first_old=t;
            if(b.press&&first_new<0)first_new=t;
            if((a.press||b.press)&&std::abs(30-camera(t))>size*.5f)++false_press_ticks;
        }
        if(first_old<0||first_new<0){++misses;continue;}
        sum_old+=first_old;sum_new+=first_new;worst_old=std::max(worst_old,first_old);worst_new=std::max(worst_new,first_new);
        if(size==20&&belief==80&&ratio==1&&drop==0&&seed==1){nominal_old=first_old;nominal_new=first_new;}
    }
    std::cout<<"{\"fixture\":\"stationary acquisition;80ms video lag;50FPS\",\"cases\":"<<cases
        <<",\"misses\":"<<misses<<",\"false_press_ticks\":"<<false_press_ticks
        <<",\"nominal_baseline_first_ms\":"<<nominal_old<<",\"nominal_updated_first_ms\":"<<nominal_new
        <<",\"baseline_mean_first_ms\":"<<sum_old/cases<<",\"updated_mean_first_ms\":"<<sum_new/cases
        <<",\"baseline_worst_first_ms\":"<<worst_old<<",\"updated_worst_first_ms\":"<<worst_new<<"}\n";
    return misses||false_press_ticks||nominal_new>=nominal_old?1:0;
}
