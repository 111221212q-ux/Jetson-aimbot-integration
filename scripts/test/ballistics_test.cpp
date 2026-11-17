#include "core/auto_fire.h"
#include "core/ballistics.h"
#include "core/tracking_lead.h"
#include "core/fire_burst.h"

#include <cassert>
#include <iostream>

int main(){
    const auto fixed=BallisticConfig::parse("800 100 300 0 30 1");
    const auto base=fixed.predict(0,1440);
    assert(base.distance_m==300&&base.lift_px>4.11f&&base.lift_px<4.13f);
    const auto lead_config=TrackingLeadConfig::parse("60 40 150 0 1");
    assert(lead_config.horizon(0,100)==60&&lead_config.horizon(1,20)==40);
    assert(lead_config.horizon(0,50)==120&&lead_config.horizon(1,10)==80);
    assert(lead_config.horizon(0,1)==150&&lead_config.horizon(0,0)==0);
    assert(lead_config.horizon(2,50)==0&&TrackingLeadConfig{}.horizon(0,50)==0);
    const auto cs2=TrackingLeadConfig::parse("60 40 150 1 0 3 2");
    assert(cs2.classes_fit(4)&&!cs2.classes_fit(3));
    assert(cs2.horizon(3,50)==120&&cs2.horizon(2,10)==80);
    assert(std::fabs(horizontal_lead(.1f,120,true)-12)<.001f);
    assert(horizontal_lead(0,120,true)==0&&horizontal_lead(.1f,120,false)==0);
    const auto slower=BallisticConfig::parse("400 100 300 0 30 1").predict(0,1440);
    assert(std::fabs(slower.lift_px/base.lift_px-4)<1e-6);
    assert(BallisticConfig::parse("800 300 300 0 30 1").predict(0,1440).lift_px==0);
    const auto box=BallisticConfig::parse("800 100 150 120 30 1");
    assert(box.predict(60,1440).distance_m==300&&box.predict(60,1440).lift_px==base.lift_px);
    assert(box.predict(0,1440).distance_m==0&&box.predict(1,1440).distance_m==0);

    SniperAdsGate ads;
    assert(ads.ready(1,-1,false,0));
    assert(!ads.ready(2,300,true,1));
    assert(!ads.ready(2,300,true,300000));
    assert(ads.ready(2,300,true,300001));
    assert(!ads.ready(1,300,true,301000));
    assert(!ads.ready(1,300,false,500000));
    assert(!ads.ready(1,300,true,500001));
    assert(!ads.ready(1,300,true,800000));
    assert(ads.ready(1,300,true,800001));
    assert(ads.ready(2,0,true,800002));

    AutoFire fire;
    AutoFireConfig config;config.enabled=true;config.observe_only=false;config.confirm_frames=1;
    FireFrame f;f.valid=f.armed=true;f.box.sequence=1;f.box.enemy=true;f.box.confidence=1;
    f.box.cy=f.box.aim_y=10;f.box.w=f.box.h=6;
    assert(fire.step(config,f).reason==FireReason::Alignment);
    f.reference_y=10;f.ads_ready=false;
    assert(fire.step(config,f).reason==FireReason::AdsSettling);
    f.ads_ready=true;f.ballistic_ready=false;
    assert(fire.step(config,f).reason==FireReason::BallisticRange);
    f.ballistic_ready=true;
    assert(fire.step(config,f).press);
    for(float speed:{-.1f,.1f}){
        const float lead=horizontal_lead(speed,lead_config.horizon(0,50),true);
        f.box.aim_x=f.box.cx=-lead;
        f.reference_x=0;
        assert(fire.step(config,f).reason==FireReason::Alignment);
        f.reference_x=-lead;
        assert(fire.step(config,f).press);
    }
    FireBurst burst;
    bool accepted=false;
    int clicks=0,rounds=0;
    int64_t last_release=-1000;
    for(int64_t t=0;t<10000;++t){
        bool desired=burst.step(true,false,accepted,t,100,300);
        if(desired&&!accepted){
            if(t-last_release>=300){
                if(rounds)assert(clicks>=1&&clicks<=3);
                clicks=0;++rounds;
            }
            assert(t-last_release>=17);
            ++clicks;
        }
        if(!desired&&accepted)last_release=t;
        accepted=desired;
    }
    assert(rounds>10&&clicks<=3);
    FireBurst cs2_burst;
    accepted=false;
    clicks=rounds=0;
    last_release=-1000;
    for(int64_t t=0;t<12000;++t){
        const bool desired=cs2_burst.step(true,false,accepted,t,100,400,1,2);
        if(desired&&!accepted){
            if(t-last_release>=400){
                if(rounds)assert(clicks>=1&&clicks<=2);
                clicks=0;
                ++rounds;
            }else assert(t-last_release==83);
            ++clicks;
        }
        if(!desired&&accepted)last_release=t;
        accepted=desired;
    }
    assert(rounds>10&&clicks<=2);
    FireBurst interrupted;
    assert(interrupted.step(true,false,false,0,100,300));
    assert(interrupted.step(true,false,true,1,100,300));
    assert(!interrupted.step(true,true,true,2,100,300));
    assert(!interrupted.step(true,false,true,350,100,300));
    assert(!interrupted.step(true,false,false,351,100,300));
    assert(!interrupted.step(true,false,false,650,100,300));
    assert(interrupted.step(true,false,false,651,100,300));
    std::cout<<"Sniper velocity, range, impact alignment, ADS timing and CS2 burst cadence passed\n";
}
