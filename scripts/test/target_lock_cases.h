#pragma once
#include "core/target_lock.h"

template<class Check> void fast_target_cases(Check check){
    auto head=[](float x,float y=0,int cls=1){return AimCandidate{x,y,8,10,x,y,.8f,cls,0};};
    auto select=[](TargetLock& lock,std::vector<AimCandidate> c,double t,double camera=0){
        return lock.select(c,t,true,300,200,camera,0,0,0,2);
    };
    TargetLock lock;
    check(select(lock,{head(0)},0).index==0,"Initial observed head is acquired");
    check(select(lock,{head(20)},20).index<0,"One displaced detection cannot establish a new trajectory");
    check(select(lock,{head(40)},40).index==0,"Third observation corroborates a one-pixel/ms target");
    for(int i=3;i<=10;++i)check(select(lock,{head(float(i*20))},i*20).index==0,"Observation velocity maintains non-overlapping fast heads");
    check(select(lock,{},220).index<0,"Missing detection never produces a predicted target");
    auto recovered=select(lock,{head(240)},240);
    check(recovered.index==0&&recovered.reseed,"Observed gap recovery clears controller prediction state");
    lock=TargetLock{};
    select(lock,{head(0)},0);
    select(lock,{head(40)},20);
    check(select(lock,{head(80)},40).index==0,"Association reaches the configured per-axis speed limit");
    lock=TargetLock{};
    select(lock,{head(0)},0);
    select(lock,{head(10)},20,10);
    check(select(lock,{head(20)},40,20).index==0,"Fast association compensates real camera motion");
    lock=TargetLock{};
    select(lock,{head(0),head(70)},0);
    select(lock,{head(20),head(70)},20);
    check(select(lock,{head(40),head(70)},40).index<0,"Visible neighbours disable expanded recovery");
    check(select(lock,{head(60)},60).index<0,"Disappearing neighbours do not silently re-enable expanded recovery");
    lock.select(std::vector<AimCandidate>{head(0)},80,false,300,200,0,0,0,0,2);
    select(lock,{head(0)},100);select(lock,{head(20)},120);
    check(select(lock,{head(40)},140).index==0,"A released engagement can begin a fresh isolated fast track");
    lock=TargetLock{};
    select(lock,{head(0),head(40)},0);
    for(int i=1;i<=5;++i)check(select(lock,{head(40)},i*20).index<0,"Known neighbour cannot replace an occluded target");
    lock=TargetLock{};
    select(lock,{head(0)},0);
    check(select(lock,{head(20),head(-20)},20).index<0,"Two reachable proposals are ambiguous");
    check(select(lock,{head(40),head(-40)},40).index<0,"Ambiguity is not resolved by arbitrary proximity");
    lock=TargetLock{};
    select(lock,{head(0)},0);
    select(lock,{head(200)},20);
    check(select(lock,{head(200)},40).index<0,"A teleport outside physical reach is rejected");
    check(select(lock,{head(20,0,0)},60).index<0,"A body cannot impersonate a head during recovery");
    check(select(lock,{head(301)},80).index<0,"Fast recovery never expands FOV");
    lock=TargetLock{};
    lock.select(std::vector<AimCandidate>{head(0)},0,true,300,200);
    lock.select(std::vector<AimCandidate>{head(20)},20,true,300,200);
    check(lock.select(std::vector<AimCandidate>{head(40)},40,true,300,200).index<0,"Omitting the flag preserves strict-overlap matching");

    auto body=[](float x){return AimCandidate{x,16,16,30,x,16,.8f,0,0};};
    auto supported=[](TargetLock& tracker,std::vector<AimCandidate> heads,
                      std::vector<AimCandidate> bodies,double t){
        const HeadSupport support{1,20,bodies};
        return tracker.select(heads,t,true,300,200,0,0,.3f,0,2,0,0,&support);
    };
    lock=TargetLock{};
    check(!supported(lock,{}, {body(0)},0).continue_prediction,"A body cannot start a head track");
    supported(lock,{head(0)},{body(0)},0);
    auto gap=supported(lock,{}, {body(3)},10);
    check(gap.index<0&&gap.continue_prediction,"One matched body can support a missing head frame");
    auto real=supported(lock,{head(6)}, {body(6)},20);
    check(real.index==0&&!real.reseed,"A head after a supported gap preserves the estimator");
    check(supported(lock,{}, {body(9)},30).continue_prediction&&
          !supported(lock,{}, {body(12)},40).continue_prediction,"Two consecutive missing heads expire");
    check(supported(lock,{head(15)},{body(15)},50).reseed,"A full dropout still requires a reseed");
    lock=TargetLock{};
    supported(lock,{head(0)},{body(0)},0);
    check(!supported(lock,{}, {body(-1),body(3)},10).continue_prediction,"Ambiguous body matches expire");
    lock=TargetLock{};
    supported(lock,{head(0)},{body(0),body(1)},0);
    check(!supported(lock,{}, {body(3)},10).continue_prediction,"An ambiguous original pair cannot support a gap");
    lock=TargetLock{};
    supported(lock,{head(0)},{body(0)},0);
    check(!supported(lock,{}, {body(50)},10).continue_prediction,"A passing body does not support another head");
    lock=TargetLock{};
    supported(lock,{head(0)},{body(0)},0);
    check(!supported(lock,{}, {body(7)},25).continue_prediction,"Late body detections cannot extend a head track");
    lock=TargetLock{};
    supported(lock,{head(0),head(50)},{body(0),body(50)},0);
    check(!supported(lock,{}, {body(3)},10).continue_prediction,"The fallback is disabled after observing multiple heads");
}
