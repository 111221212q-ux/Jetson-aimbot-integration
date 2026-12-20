#pragma once

#include <cmath>
#include <cstdint>

// Switches the aim point to body center during sustained automatic fire once
// continuous shots reach min_shots (default 4). Shot timing derives directly
// from the active weapon's firing period (60000 / rpm), matching Recoil::step.
class SprayBodyMode {
    bool firing_ = false;
    bool active_ = false;
    double start_ms_ = 0.0;

public:
    bool step(bool enabled, bool permitted, bool firing,
              double now_ms, double shot_period_ms, int min_shots) {
        if (!enabled || !permitted || !firing ||
            !std::isfinite(now_ms) || !std::isfinite(shot_period_ms) ||
            shot_period_ms <= 0.0 || min_shots < 1) {
            firing_ = false;
            active_ = false;
            return false;
        }
        if (!firing_) {
            firing_ = true;
            start_ms_ = now_ms;
        } else if (now_ms < start_ms_) {
            start_ms_ = now_ms;
        }
        const int shots = int(std::floor((now_ms - start_ms_) / shot_period_ms)) + 1;
        active_ = shots >= min_shots;
        return active_;
    }

    bool active() const { return active_; }
    void reset() { firing_ = false; active_ = false; start_ms_ = 0.0; }
};
