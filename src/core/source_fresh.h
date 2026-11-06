#pragma once
#include <cstdint>
#include <cmath>

// Epoch0 keeps sources without an external clock on publication-time semantics.
// A network target expires independently of t_pub; a disconnected/replaced stream
// cannot extend a previously published target's validity with later raw frames.
struct SourceStamp {
    uint64_t epoch=0;
    int64_t valid_until_us=0;
    float period_ms=0;
    float pixels_per_unit=1;
};
inline bool source_fresh(SourceStamp source,uint64_t stream_epoch,int64_t now_us){
    return source.epoch==0||(source.epoch==stream_epoch&&source.valid_until_us>now_us&&
        std::isfinite(source.pixels_per_unit)&&source.pixels_per_unit>0);
}
inline float source_period(SourceStamp source,float fallback){
    return source.epoch&&std::isfinite(source.period_ms)&&source.period_ms>0?source.period_ms:fallback;
}
