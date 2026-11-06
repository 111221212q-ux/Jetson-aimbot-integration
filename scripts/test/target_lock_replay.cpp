#include <iostream>
#include <string>
#include "core/target_lock.h"
#include "target_lock_cases.h"

// A frozen header can be supplied by the benchmark to compare the exact
// deployed matcher without changing shared scenarios or production code.
#ifdef BASELINE_HEADER
#define AimCandidate OverlapCandidate
#define AimSelection OverlapSelection
#define TargetLock OverlapLock
#include BASELINE_HEADER
#undef AimCandidate
#undef AimSelection
#undef TargetLock
#endif

int main(int argc,char** argv){
    if(argc>1&&std::string(argv[1])=="--selftest"){
        int failed=0,total=0;
        fast_target_cases([&](bool ok,const char* message){++total;if(!ok){++failed;std::cerr<<"FAIL "<<message<<'\n';}});
        std::cout<<total<<" cases, "<<failed<<" failures\n";return failed?1:0;
    }
    TargetLock tracker;
#ifdef BASELINE_HEADER
    OverlapLock baseline;
#endif
    std::string op;
    while(std::cin>>op){
        if(op=="R"){
            tracker=TargetLock{};
#ifdef BASELINE_HEADER
            baseline=OverlapLock{};
#endif
            continue;
        }
        double t,cx,cy;int engaged,n;float fov,hold,vx,vy,speed;
        std::cin>>t>>engaged>>fov>>hold>>cx>>cy>>vx>>vy>>speed>>n;
        std::vector<AimCandidate> candidates(n);
        for(auto& c:candidates)std::cin>>c.class_id>>c.priority>>c.cx>>c.cy>>c.w>>c.h>>c.dx>>c.dy>>c.confidence;
        if(!std::cin)return 2;
        auto result=tracker.select(candidates,t,engaged,fov,hold,cx,cy,vx,vy,speed);
        int old_index=-1;
#ifdef BASELINE_HEADER
        std::vector<OverlapCandidate> original;
        for(auto& c:candidates)original.push_back({c.cx,c.cy,c.w,c.h,c.dx,c.dy,c.confidence,c.class_id,c.priority});
        old_index=baseline.select(original,t,engaged,fov,hold,cx,cy,vx,vy).index;
#endif
        std::cout<<old_index<<' '<<result.index<<' '<<result.reseed<<'\n';
    }
}
