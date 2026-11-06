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
}
