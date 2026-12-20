#pragma once

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <random>

// Zero-phase-lag human motor kinematics shaper for synthetic HID mouse output
// (Valorant only). Operates strictly before HID report emission so every
// emitted count enters g_counts verbatim (preserving Smith predictor accuracy).
//
// Key control-theory invariant: NEVER insert a persistent low-pass filter on
// closed-loop tracking velocity (which steals ~20-25 deg of phase margin from
// ff_pi_acc and causes tracking overshoot/ringing). Instead, all human shaping
// during active tracking is zero-phase-lag (memoryless gain/geometry modulation,
// onset S-curve ramp that settles to 1.0, bounded micro-tremor, wandering
// displacement-conserving quantization, and read-only velocity shadow for
// short post-target coast-down).
class HumanMotionShaper {
    std::mt19937 rng_;
    bool engaged_ = false;
    uint64_t last_epoch_ = 0;
    float engage_ms_ = 0.0f;
    float onset_delay_ms_ = 0.0f;
    float ramp_tau_ms_ = 18.0f;
    float init_dist_ = 0.0f;
    float session_cadence_ = 1.0f;  // AR(1) temporally correlated hand pace
    float speed_scale_ = 1.0f;
    float lr_asym_ = 0.03f;         // Subtle right/left wrist sweep asymmetry
    float arc_curv_ = 0.0f;
    float s_curve_sign_ = 0.0f;
    float xy_couple_ = 0.0f;
    float sub_bias_x_ = 0.0f, sub_bias_y_ = 0.0f;
    float sub_decay_ms_ = 45.0f;
    float verify_ms_ = 0.0f;
    bool verify_done_ = true;
    float rhythm_phase_ = 0.0f;
    float rhythm_omega_ = 0.025f;
    float onset_vx_ = 0.0f, onset_vy_ = 0.0f;   // Initial hand momentum for C1 onset blend
    float shadow_vx_ = 0.0f, shadow_vy_ = 0.0f; // Read-only shadow velocity for post-kill coast
    float phys_vx_ = 0.0f, phys_vy_ = 0.0f;
    float tremor_vx_ = 0.0f, tremor_vy_ = 0.0f;
    float wander_x_ = 0.0f, wander_y_ = 0.0f;
    float click_dip_vx_ = 0.0f, click_dip_vy_ = 0.0f;
    float click_dip_rem_ms_ = 0.0f;
    float quant_jit_x_ = 0.0f, quant_jit_y_ = 0.0f;
    float coast_ms_ = 0.0f;

    float uniform(float lo, float hi) {
        return std::uniform_real_distribution<float>(lo, hi)(rng_);
    }
    float normal(float stddev) {
        return std::normal_distribution<float>(0.0f, stddev)(rng_);
    }
    float skewed(float lo, float mode, float hi) {
        const float u = uniform(0.0f, 1.0f);
        const float fc = (mode - lo) / std::max(hi - lo, 1e-5f);
        if (u < fc) return lo + std::sqrt(u * (hi - lo) * (mode - lo));
        return hi - std::sqrt((1.0f - u) * (hi - lo) * (hi - mode));
    }
    static float smoothstep(float edge0, float edge1, float x) {
        if (edge1 <= edge0) return x >= edge1 ? 1.0f : 0.0f;
        const float t = std::clamp((x - edge0) / (edge1 - edge0), 0.0f, 1.0f);
        return t * t * (3.0f - 2.0f * t);
    }

    void begin_engagement(bool brand_new_engagement, float init_ex, float init_ey) {
        engaged_ = true;
        engage_ms_ = 0.0f;
        coast_ms_ = 0.0f;
        init_dist_ = std::hypot(init_ex, init_ey);
        verify_ms_ = 0.0f;
        verify_done_ = init_dist_ < 55.0f;

        // C1 physical handoff: if user's hand is already sweeping toward target,
        // shorten onset pause and blend smoothly from current hand speed.
        const float p_speed = std::hypot(phys_vx_, phys_vy_);
        float aligned_phys = 0.0f;
        if (p_speed > 0.05f && init_dist_ > 1.0f) {
            aligned_phys = (phys_vx_ * init_ex + phys_vy_ * init_ey) / (p_speed * init_dist_);
        }
        const bool riding_hand = aligned_phys > 0.45f && p_speed > 0.15f;
        if (riding_hand) {
            onset_delay_ms_ = skewed(1.0f, 3.0f, 7.0f);
            onset_vx_ = phys_vx_ * 0.6f;
            onset_vy_ = phys_vy_ * 0.6f;
        } else if (brand_new_engagement) {
            onset_delay_ms_ = skewed(7.0f, 12.0f, 20.0f);
            onset_vx_ = onset_vy_ = 0.0f;
        } else {
            onset_delay_ms_ = skewed(3.0f, 6.0f, 11.0f);
            onset_vx_ = shadow_vx_ * 0.5f;
            onset_vy_ = shadow_vy_ * 0.5f;
        }

        ramp_tau_ms_ = skewed(14.0f, 19.0f, 26.0f);

        // Temporally correlated AR(1) pace drift (tight [0.92, 1.06] so we never
        // over-drive loop gain above critical damping).
        session_cadence_ = std::clamp(0.65f * session_cadence_ + 0.35f * uniform(0.93f, 1.05f), 0.92f, 1.06f);
        speed_scale_ = std::clamp(session_cadence_ + normal(0.025f), 0.90f, 1.06f);

        // Organic C-arc or subtle S-arc wrist sweep (gentle max 11% so no sideways miss)
        arc_curv_ = uniform(-0.11f, 0.11f);
        if (std::fabs(arc_curv_) < 0.03f) arc_curv_ = (arc_curv_ >= 0.0f ? 0.035f : -0.035f);
        s_curve_sign_ = (uniform(0.0f, 1.0f) < 0.35f) ? (arc_curv_ >= 0.0f ? -1.0f : 1.0f) : 0.0f;
        xy_couple_ = uniform(-0.05f, 0.05f);

        rhythm_phase_ = uniform(0.0f, 6.2831853f);
        rhythm_omega_ = uniform(0.019f, 0.036f);

        // Subtle two-stage primary micro-bias on large flicks only (capped ±1.8 px
        // and fast decay so it never causes overshoot past the head).
        if (init_dist_ > 45.0f) {
            const float ux = init_ex / init_dist_, uy = init_ey / init_dist_;
            const float mag = std::clamp(init_dist_ * skewed(-0.025f, 0.005f, 0.022f), -1.8f, 1.8f);
            sub_bias_x_ = ux * mag;
            sub_bias_y_ = uy * mag;
            sub_decay_ms_ = skewed(32.0f, 45.0f, 62.0f);
        } else {
            sub_bias_x_ = sub_bias_y_ = 0.0f;
        }

        wander_x_ = std::clamp(uniform(-0.85f, 0.85f), -1.0f, 1.0f);
        wander_y_ = std::clamp(uniform(-0.70f, 0.70f), -0.9f, 0.9f);
    }

public:
    explicit HumanMotionShaper(uint32_t seed = 0)
        : rng_(seed ? seed : std::random_device{}()) {
        lr_asym_ = uniform(0.02f, 0.05f) * (uniform(0.0f, 1.0f) < 0.5f ? 1.0f : -1.0f);
    }

    void observe_physical(float real_dx_px, float real_dy_px, float dt_ms) {
        const float alpha = 1.0f - std::exp(-dt_ms / 18.0f);
        const float inst_vx = real_dx_px / std::max(dt_ms, 0.5f);
        const float inst_vy = real_dy_px / std::max(dt_ms, 0.5f);
        phys_vx_ += alpha * (inst_vx - phys_vx_);
        phys_vy_ += alpha * (inst_vy - phys_vy_);
    }

    void notify_click() {
        click_dip_rem_ms_ = skewed(14.0f, 18.0f, 22.0f);
        const float total_dy = skewed(0.45f, 0.75f, 1.10f);
        const float total_dx = normal(0.25f);
        click_dip_vx_ = std::clamp(total_dx / click_dip_rem_ms_, -0.04f, 0.04f);
        click_dip_vy_ = std::clamp(total_dy / click_dip_rem_ms_, 0.015f, 0.07f);
    }

    bool in_onset_pause() const {
        return engaged_ && engage_ms_ < onset_delay_ms_;
    }

    void reset() {
        engaged_ = false;
        engage_ms_ = 0.0f;
        onset_delay_ms_ = 0.0f;
        coast_ms_ = 0.0f;
        verify_ms_ = 0.0f;
        verify_done_ = true;
        sub_bias_x_ = sub_bias_y_ = 0.0f;
        onset_vx_ = onset_vy_ = 0.0f;
        shadow_vx_ = shadow_vy_ = 0.0f;
        tremor_vx_ = tremor_vy_ = 0.0f;
        click_dip_rem_ms_ = 0.0f;
    }

    // Brief gentle inertia follow-through (<=18 ms, tau 7 ms) when target vanishes
    // mid-flick; uses read-only shadow velocity so active tracking has 0 phase lag.
    bool coast(float& vcx, float& vcy, float max_vx, float max_vy, float dt_ms) {
        if (!engaged_ || coast_ms_ >= 18.0f) {
            reset();
            vcx = vcy = 0.0f;
            return false;
        }
        coast_ms_ += dt_ms;
        const float decay = std::exp(-dt_ms / 7.0f);
        shadow_vx_ *= decay;
        shadow_vy_ *= decay;
        if (std::hypot(shadow_vx_, shadow_vy_) < 0.04f) {
            reset();
            vcx = vcy = 0.0f;
            return false;
        }
        vcx = std::clamp(shadow_vx_, -max_vx, max_vx);
        vcy = std::clamp(shadow_vy_, -max_vy, max_vy);
        return true;
    }

    // Displacement-conserving organic quantization (wandering ±0.22 count threshold).
    void quantize(float& rem_x, float& rem_y, int& sx, int& sy) {
        const float a = 0.18f;
        quant_jit_x_ = std::clamp(quant_jit_x_ * (1.0f - a) + normal(0.09f), -0.22f, 0.22f);
        quant_jit_y_ = std::clamp(quant_jit_y_ * (1.0f - a) + normal(0.09f), -0.22f, 0.22f);
        const float tx = 1.0f + quant_jit_x_;
        const float ty = 1.0f + quant_jit_y_;
        auto emit = [](float& rem, float thr) -> int {
            if (std::fabs(rem) < thr) return 0;
            const int s = std::clamp(int(std::trunc(rem)), -120, 120);
            rem -= float(s);
            return s;
        };
        sx = emit(rem_x, tx);
        sy = emit(rem_y, ty);
    }

    void aim_offset(float& ox, float& oy) const {
        if (!engaged_) {
            ox = oy = 0.0f;
            return;
        }
        ox = wander_x_ + sub_bias_x_;
        oy = wander_y_ + sub_bias_y_;
    }

    // Zero-phase-lag velocity shaping on each 1 kHz control tick.
    void shape(float& vcx, float& vcy, float ex, float ey,
               float max_vx, float max_vy, uint64_t epoch, float dt_ms) {
        const bool new_engage = !engaged_;
        if (new_engage || epoch != last_epoch_) {
            last_epoch_ = epoch;
            begin_engagement(new_engage, ex, ey);
        }
        coast_ms_ = 0.0f;
        engage_ms_ += dt_ms;

        // Slow aim-point micro-breathing (OU process, tau ~ 240 ms, clamped ±1.0 px).
        const float w_alpha = 1.0f - std::exp(-dt_ms / 240.0f);
        wander_x_ = std::clamp(wander_x_ * (1.0f - w_alpha) + normal(0.09f), -1.0f, 1.0f);
        wander_y_ = std::clamp(wander_y_ * (1.0f - w_alpha) + normal(0.08f), -0.9f, 0.9f);

        // Onset pause: blend cleanly from initial hand momentum (decays smoothly to 0).
        if (engage_ms_ < onset_delay_ms_) {
            const float decay = std::exp(-dt_ms / 10.0f);
            onset_vx_ *= decay;
            onset_vy_ *= decay;
            vcx = std::clamp(onset_vx_, -max_vx, max_vx);
            vcy = std::clamp(onset_vy_, -max_vy, max_vy);
            shadow_vx_ = vcx;
            shadow_vy_ = vcy;
            return;
        }
        const float active_ms = engage_ms_ - onset_delay_ms_;
        const float onset_env = smoothstep(0.0f, ramp_tau_ms_, active_ms);

        // Decay primary bias quickly when approaching target (never lingers to cause overshoot).
        const float dist = std::hypot(ex, ey);
        if (std::hypot(sub_bias_x_, sub_bias_y_) > 0.04f) {
            const float tau_b = (dist < 24.0f || active_ms > sub_decay_ms_) ? 16.0f : 80.0f;
            const float b_decay = std::exp(-dt_ms / tau_b);
            sub_bias_x_ *= b_decay;
            sub_bias_y_ *= b_decay;
        } else {
            sub_bias_x_ = sub_bias_y_ = 0.0f;
        }

        // Brief visual-verification softening (~10-16 ms) on large flicks entering 8-14 px
        float verify_gain = 1.0f;
        if (!verify_done_ && dist < 14.0f && dist > 4.0f && active_ms > 20.0f) {
            if (verify_ms_ <= 0.0f) verify_ms_ = skewed(8.0f, 12.0f, 17.0f);
        }
        if (verify_ms_ > 0.0f) {
            verify_ms_ -= dt_ms;
            verify_gain = 0.80f;
            if (verify_ms_ <= 0.0f) {
                verify_ms_ = 0.0f;
                verify_done_ = true;
            }
        }

        // Zero-phase-lag cadence, subtle L/R wrist asymmetry, and 3-6 Hz rhythm (±7%)
        rhythm_phase_ += rhythm_omega_ * dt_ms;
        if (rhythm_phase_ > 6.2831853f) rhythm_phase_ -= 6.2831853f;
        const float rhythm_mod = 1.0f + 0.07f * std::sin(rhythm_phase_) * smoothstep(4.0f, 35.0f, dist);
        const float asym_x = 1.0f + (vcx >= 0.0f ? lr_asym_ : -lr_asym_) * smoothstep(5.0f, 30.0f, dist);
        const float cadence = (1.0f + (speed_scale_ - 1.0f) * smoothstep(3.0f, 25.0f, dist)) * rhythm_mod * verify_gain;

        // Gentle yield when physical hand actively pulls opposite to synthetic command
        float yield_gain = 1.0f;
        const float p_speed = std::hypot(phys_vx_, phys_vy_);
        const float c_speed = std::hypot(vcx, vcy);
        if (p_speed > 0.25f && c_speed > 0.05f) {
            const float cos_ang = (phys_vx_ * vcx + phys_vy_ * vcy) / (p_speed * c_speed);
            if (cos_ang < -0.5f) yield_gain = 0.78f;
        }

        // Blend cleanly from onset hand momentum into zero-lag shaped velocity
        const float hand_carry = 1.0f - onset_env;
        float tx = onset_vx_ * hand_carry + vcx * onset_env * cadence * asym_x * yield_gain;
        // Slightly gentler Y onset ramp (pitch naturally lags yaw slightly on flick start, 0 lag once active)
        const float y_env = smoothstep(0.0f, ramp_tau_ms_ * 1.18f, active_ms);
        float ty = onset_vy_ * (1.0f - y_env) + vcy * y_env * cadence * yield_gain;

        // Soft hand-rest micro-deadband inside 1.2 px when nearly stationary
        const float cmd_speed = std::hypot(tx, ty);
        if (dist < 1.2f && cmd_speed < 0.06f) {
            const float rest_gate = smoothstep(0.4f, 1.2f, dist);
            tx *= rest_gate;
            ty *= rest_gate;
        }

        // Organic C-curve / S-curve wrist-pivot arc + subtle X->Y coupling (0 inside 6 px)
        const float t_speed = std::hypot(tx, ty);
        if (t_speed > 1e-4f && dist > 6.0f) {
            const float arc_bell = smoothstep(6.0f, 30.0f, dist) * (1.0f - smoothstep(145.0f, 350.0f, dist));
            const float s_blend = s_curve_sign_ * 0.40f * (1.0f - smoothstep(14.0f, 55.0f, dist));
            const float eff_curv = arc_curv_ + s_blend * std::fabs(arc_curv_);
            const float ux = tx / t_speed, uy = ty / t_speed;
            const float perp = eff_curv * arc_bell * t_speed;
            tx += -uy * perp;
            ty += ux * perp + xy_couple_ * arc_bell * tx;
        }

        // Click-onset index-finger micro-dip (smooth 0.45-1.1 px shell press)
        float dip_x = 0.0f, dip_y = 0.0f;
        if (click_dip_rem_ms_ > 0.0f) {
            click_dip_rem_ms_ = std::max(0.0f, click_dip_rem_ms_ - dt_ms);
            dip_x = click_dip_vx_;
            dip_y = click_dip_vy_;
        }

        // Band-limited physiological micro-tremor (~10 Hz OU process)
        const float tr_alpha = 1.0f - std::exp(-dt_ms / 16.0f);
        const float tr_scale = 0.008f + 0.012f * smoothstep(2.0f, 45.0f, dist);
        tremor_vx_ = std::clamp(tremor_vx_ * (1.0f - tr_alpha) + normal(tr_scale * 0.45f), -0.024f, 0.024f);
        tremor_vy_ = std::clamp(tremor_vy_ * (1.0f - tr_alpha) + normal(tr_scale * 0.45f), -0.024f, 0.024f);
        const float move_gate = smoothstep(0.01f, 0.08f, std::hypot(tx, ty));

        vcx = std::clamp(tx + tremor_vx_ * move_gate + dip_x, -max_vx, max_vx);
        vcy = std::clamp(ty + tremor_vy_ * move_gate + dip_y, -max_vy, max_vy);

        // Read-only shadow velocity for gentle post-kill coast (never lags active tracking!)
        const float sh_a = 1.0f - std::exp(-dt_ms / 8.0f);
        shadow_vx_ += sh_a * (vcx - shadow_vx_);
        shadow_vy_ += sh_a * (vcy - shadow_vy_);
    }
};
