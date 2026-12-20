#pragma once

#include <cstdint>

struct CrouchDecision {
    bool press_crouch = false;
    bool hold_fire = false;
};

// Pre-fire crouch controller for Valorant / CS2 (outputs Mouse4 / SIDE_KEY2).
// Starts holding crouch early as soon as an eligible enemy enters approach range
// while armed, guarantees at least lead_ms of crouch time before the first
// automatic shot fires, and releases immediately when the target disappears or
// when disarmed (optional hold_ms grace defaults to 0 ms).
class PreFireCrouch {
    bool crouching_ = false;
    bool phys_held_ = false;
    int64_t crouch_started_ms_ = 0;
    int64_t last_engage_ms_ = 0;

public:
    CrouchDecision step(bool enabled, bool armed, bool target_approaching,
                        bool wants_fire, bool firing_active, bool physical_crouch,
                        int64_t now_ms, int lead_ms, int hold_ms = 0) {
        if (!enabled || !armed) {
            crouching_ = false;
            if (physical_crouch) {
                if (!phys_held_) {
                    phys_held_ = true;
                    crouch_started_ms_ = now_ms;
                }
            } else {
                phys_held_ = false;
            }
            return {false, false};
        }

        const bool engage = target_approaching || wants_fire || firing_active;
        if (engage) {
            if (!crouching_) {
                crouching_ = true;
                if (!phys_held_) crouch_started_ms_ = now_ms;
            }
            last_engage_ms_ = now_ms;
        } else if (crouching_ && now_ms - last_engage_ms_ >= hold_ms) {
            crouching_ = false;
        }

        if (physical_crouch) {
            if (!phys_held_) {
                phys_held_ = true;
                if (!crouching_) crouch_started_ms_ = now_ms;
            }
        } else {
            phys_held_ = false;
        }

        if (!crouching_) return {false, false};
        const bool settled = lead_ms <= 0 || (now_ms - crouch_started_ms_) >= lead_ms;
        const bool hold_fire = wants_fire && !settled && !firing_active;
        return {true, hold_fire};
    }
};
