#pragma once
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <limits>
#include <sstream>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

struct RecoilConfig {
    bool enabled=false,observe_only=true,reference_mode=false,combined_mode=false;
    double period_ms=0;
    double px_per_count_x=1,px_per_count_y=1;
    double direct_percent=50; // Equal split for NRC3.
    std::vector<std::pair<double,double>> points;
    int burst_rounds=0;
    std::vector<double> shot_starts;
    static RecoilConfig parse(const std::string& text){
        std::istringstream in(text);std::string magic,extra;int observe=-1,rounds=0;RecoilConfig c;
        in>>magic;
        const bool timed=magic=="NRC5";
        if(timed)in>>magic;
        if(!(in>>observe>>c.period_ms>>rounds)||(magic!="NRC1"&&magic!="NRC2"&&magic!="NRC3"&&magic!="NRC4")||
           (observe!=0&&observe!=1)||!std::isfinite(c.period_ms)||c.period_ms<20||c.period_ms>60000||
           rounds<1||rounds>500)throw std::invalid_argument("Invalid recoil header");
        c.enabled=true;c.observe_only=observe;
        c.combined_mode=magic=="NRC3"||magic=="NRC4";c.reference_mode=magic!="NRC1";
        if(c.combined_mode&&(!(in>>c.px_per_count_x>>c.px_per_count_y)||
           !(c.px_per_count_x>=.0001&&c.px_per_count_x<=1000)||
           !(c.px_per_count_y>=.0001&&c.px_per_count_y<=1000)))
            throw std::invalid_argument("Invalid recoil pixel scale");
        if(magic=="NRC4"&&(!(in>>c.direct_percent)||!(c.direct_percent>=0&&c.direct_percent<=100)))
            throw std::invalid_argument("Invalid direct recoil percentage");
        if(timed&&(!(in>>c.burst_rounds)||c.burst_rounds<2||c.burst_rounds>500))
            throw std::invalid_argument("Invalid recoil burst size");
        for(int i=0;i<=rounds;++i){double x,y;
            if(!(in>>x>>y)||!std::isfinite(x)||!std::isfinite(y)||
               std::max(std::abs(x),std::abs(y))>std::numeric_limits<int32_t>::max())
                throw std::invalid_argument("Invalid recoil point");
            if(!i&&(x!=0||y!=0))throw std::invalid_argument("Recoil origin must be zero");
            if(i&&(std::abs(x-c.points.back().first)/c.period_ms>32767||
                   std::abs(y-c.points.back().second)/c.period_ms>32767))
                throw std::invalid_argument("Recoil exceeds signed16 per-millisecond range");
            if(c.combined_mode&&(std::abs(x)/c.px_per_count_x>std::numeric_limits<int32_t>::max()||
                                std::abs(y)/c.px_per_count_y>std::numeric_limits<int32_t>::max()||
               (i&&(std::abs(x-c.points.back().first)/c.period_ms/c.px_per_count_x>32767||
                    std::abs(y-c.points.back().second)/c.period_ms/c.px_per_count_y>32767))))
                throw std::invalid_argument("Combined recoil exceeds count range");
            c.points.emplace_back(x,y);
            if(timed&&i){
                double pause=0;
                if(!(in>>pause)||!(pause>=0&&pause<=60000)||((i-1)%c.burst_rounds&&pause!=0))
                    throw std::invalid_argument("Invalid recoil pause");
                const double previous=i==1?0:c.shot_starts.back()+c.period_ms;
                c.shot_starts.push_back(previous+pause);
            }
        }
        if(in>>extra)throw std::invalid_argument("Unexpected recoil trailing data");
        return c;
    }
};
struct RecoilReference {
    float x=0,y=0; // Predicted impact offset in native-screen pixels.
};
struct RecoilDecision {
    int dx=0,dy=0,requested_dx=0,requested_dy=0,round=0;
    bool active=false;
    RecoilReference reference;
    const char* reason="disabled";
};
inline bool recoil_firing(bool physical_left,bool auto_requested,bool auto_accepted){
    return physical_left||(auto_requested&&auto_accepted);
}
inline bool recoil_view_active(bool ads,bool hip_armed,bool physical_left,bool capture_fresh){
    return ads||(hip_armed&&physical_left&&capture_fresh);
}
class Recoil {
    bool firing_=false,cancelled_=false,finished_=false;
    bool automatic_burst_=false;
    int tail_end_=0;
    double start_=0,last_=0,px_=0,py_=0,rx_=0,ry_=0;
    int64_t accepted_x_=0,accepted_y_=0;

    static int shots_started(const RecoilConfig& c,double elapsed){
        return int(std::upper_bound(c.shot_starts.begin(),c.shot_starts.end(),elapsed)-c.shot_starts.begin());
    }
    void reset(){
        firing_=cancelled_=finished_=automatic_burst_=false;
        tail_end_=0;px_=py_=rx_=ry_=0;accepted_x_=accepted_y_=0;
    }
public:
    void accept(int x,int y){accepted_x_+=x;accepted_y_+=y;}
    RecoilDecision step(const RecoilConfig& c,double now,bool permitted,bool ads,bool firing,bool automatic=false){
        RecoilDecision r;
        if(!c.enabled||c.points.size()<2){reset();return r;}
        const int rounds=int(c.points.size())-1;
        const bool timed=!c.shot_starts.empty();
        if(timed&&(!permitted||!ads)){
            if(!firing)reset();
            else firing_=cancelled_=true;
            r.reason=permitted?"waiting_ads":"disarmed";
            return r;
        }
        if(timed&&firing_&&(!std::isfinite(now)||now<last_||now-last_>c.period_ms))
            cancelled_=true;
        if(timed&&!cancelled_&&firing&&tail_end_&&tail_end_<rounds&&now-start_>=c.shot_starts[tail_end_])
            reset();
        if(firing){
            tail_end_=0;
        }else{
            if(timed&&firing_&&!tail_end_&&!finished_&&!cancelled_&&permitted&&ads){
                const int started=shots_started(c,last_-start_);
                if(started)tail_end_=std::min(((started-1)/c.burst_rounds+1)*c.burst_rounds,rounds);
            }else if(!timed&&automatic_burst_&&!finished_&&!cancelled_&&permitted&&ads){
                // The last accepted hold identifies the segment to finish.
                tail_end_=std::min(int((last_-start_)/c.period_ms)+1,rounds);
            }
            if(!tail_end_||!permitted||!ads||cancelled_){
                reset();r.reason="waiting_fire";return r;
            }
            if(timed&&last_-start_>=c.shot_starts[tail_end_-1]+c.period_ms){
                if(tail_end_==rounds||now-start_>=c.shot_starts[tail_end_])reset();
                else last_=now;
                r.reason="waiting_fire";return r;
            }
        }
        if(!firing_){firing_=true;start_=last_=now;}
        if(!std::isfinite(now)||now<last_||now-last_>c.period_ms)cancelled_=true;
        last_=now;
        automatic_burst_=firing&&automatic&&permitted&&ads;
        if(cancelled_){r.reason="timing_gap";return r;}
        const int end=tail_end_?tail_end_:rounds;
        const double elapsed=now-start_;
        const int started=timed?std::min(shots_started(c,elapsed),end):0;
        const double phase=timed?(started?started-1+
            std::clamp((elapsed-c.shot_starts[started-1])/c.period_ms,0.,1.):0.):
            std::clamp(elapsed/c.period_ms,0.,double(end));
        const int i=std::min(int(phase),rounds-1);const double f=phase-i;
        const double x=c.points[i].first+(c.points[i+1].first-c.points[i].first)*f;
        const double y=c.points[i].second+(c.points[i+1].second-c.points[i].second)*f;
        r.round=timed?started:std::min(int(phase)+1,end);
        const bool gate=permitted&&ads&&!finished_;
        if(gate){
            r.active=true;r.reason=c.observe_only?"observe":timed&&!started?"charging":
                tail_end_?"finishing_shot":"active";
            // The point that needs aligning is opposite the correction direction.
            if(c.reference_mode&&!c.observe_only&&phase<rounds){
                r.reference={float(accepted_x_*c.px_per_count_x-x),
                             float(accepted_y_*c.px_per_count_y-y)};
            }
            if(!c.reference_mode||c.combined_mode){
                const double direct_share=c.direct_percent/100;
                const double sx=c.combined_mode?direct_share/c.px_per_count_x:1;
                const double sy=c.combined_mode?direct_share/c.px_per_count_y:1;
                const double dx=(x-px_)*sx+rx_,dy=(y-py_)*sy+ry_;
                r.requested_dx=int(std::clamp(std::trunc(dx),-32767.,32767.));
                r.requested_dy=int(std::clamp(std::trunc(dy),-32767.,32767.));
                rx_=dx-r.requested_dx;ry_=dy-r.requested_dy;
                if(!c.observe_only){r.dx=r.requested_dx;r.dy=r.requested_dy;}
            }
        }else{rx_=ry_=0;r.reason=!permitted?"disarmed":!ads?"waiting_ads":"magazine_complete";}
        px_=x;py_=y;
        if(tail_end_&&phase>=end&&(!timed||end==rounds))reset();
        else if(phase>=rounds)finished_=true;
        return r;
    }
};
