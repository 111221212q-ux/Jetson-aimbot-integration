#pragma once
#include <algorithm>

// Tag recoil feedforward separately from physical/aim motion. The matched weapon
// camera kick is its paired disturbance; counting both as manual camera motion
// would make the target estimator learn the recoil compensation as target speed.
struct TaggedHidAxis {
    int normal=0,recoil=0;
    struct Part {int normal=0,recoil=0;int total()const{return normal+recoil;}};
    void add(int n,int r){normal=std::clamp(normal+n,-32767,32767);recoil=std::clamp(recoil+r,-32767,32767);}
    Part peek()const{
        Part p;p.recoil=std::clamp(recoil,-127,127);
        p.normal=std::clamp(normal,-127-p.recoil,127-p.recoil);return p;
    }
    void commit(const Part& p){normal-=p.normal;recoil-=p.recoil;}
    void cancel_recoil(){recoil=0;}
    bool pending()const{return normal||recoil;}
};
