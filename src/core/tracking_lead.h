#pragma once

#include <algorithm>
#include <cmath>
#include <sstream>
#include <stdexcept>
#include <string>

struct TrackingLeadConfig {
    float body_ms=0,head_ms=0,max_ms=0;
    int body_class=-1,head_class=-1;
    int other_body=-1,other_head=-1;

    bool enabled() const {return max_ms>0&&(body_ms>0||head_ms>0);}

    static TrackingLeadConfig parse(const std::string& text){
        TrackingLeadConfig c;
        std::istringstream in(text);
        std::string extra;
        if(!(in>>c.body_ms>>c.head_ms>>c.max_ms>>c.body_class>>c.head_class))
            throw std::invalid_argument("Invalid tracking lead parameters");
        in>>std::ws;
        if(!in.eof()&&(!(in>>c.other_body>>c.other_head)||in>>extra))
            throw std::invalid_argument("Invalid tracking lead classes");
        if(
           !(c.body_ms>=0&&c.body_ms<=1000&&c.head_ms>=0&&c.head_ms<=1000&&c.max_ms>=0&&c.max_ms<=1000)||
           std::min({c.body_class,c.head_class,c.other_body,c.other_head})< -1||
           (c.body_ms>0&&c.body_class<0)||(c.head_ms>0&&c.head_class<0)||
           (c.body_class>=0&&c.head(c.body_class))||(c.other_body>=0&&c.head(c.other_body)))
            throw std::invalid_argument("Invalid tracking lead parameters");
        return c;
    }

    bool head(int cls) const {return cls>=0&&(cls==head_class||cls==other_head);}
    bool body(int cls) const {return cls>=0&&(cls==body_class||cls==other_body);}
    bool configured() const {return std::max({body_class,head_class,other_body,other_head})>=0;}
    bool classes_fit(int count) const {return std::max({body_class,head_class,other_body,other_head})<count;}

    float horizon(int cls,float height_px) const {
        if(!enabled()||!std::isfinite(height_px)||height_px<=0)return 0;
        // Reference heights define the units of the two operator time settings.
        const float px_ms=body(cls)?100*body_ms:head(cls)?20*head_ms:0;
        return std::min(max_ms,px_ms/height_px);
    }
};

inline float horizontal_lead(float velocity_px_per_ms,float horizon_ms,bool consistent){
    return consistent&&std::isfinite(velocity_px_per_ms)?velocity_px_per_ms*horizon_ms:0;
}
