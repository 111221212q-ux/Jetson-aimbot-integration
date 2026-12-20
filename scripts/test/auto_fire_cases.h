#pragma once
#include <limits>
#include "core/auto_fire.h"
template<class Check> void auto_fire_cases(Check check){
    AutoFireConfig c;c.enabled=true;c.observe_only=false;
    FireFrame f;f.valid=f.armed=true;f.epoch=1;f.box.sequence=1;
    f.box.w=f.box.h=20;f.box.confidence=.9f;f.box.enemy=true;f.box.sigma_x=f.box.sigma_y=.5f;
    AutoFire a;
    check(!a.step(c,f).press,"One frame cannot fire");
    for(int i=0;i<10;++i)check(!a.step(c,f).press,"Repeated control ticks never count as fresh frames");
    ++f.box.sequence;check(a.step(c,f).press,"Two distinct aligned frames request a press");
    check(a.step(c,f).press,"A confirmed fresh observation holds fire between frames");
    f.armed=false;check(!a.step(c,f).press,"Release ADS cancels immediately without aim keep-alive");
    f.armed=true;check(!a.step(c,f).press,"The same old frame cannot rearm firing");
    ++f.box.sequence;check(!a.step(c,f).press,"Rearming needs a first fresh frame");
    ++f.box.sequence;check(a.step(c,f).press,"Rearming needs a second fresh frame");
    {
        FireFrame mode=f;
        AutoFire gate;
        gate.step(c,mode);
        ++mode.box.sequence;check(gate.step(c,mode).press,"ADS starts with normal confirmation");
        mode.continuous_hip=true;
        check(gate.step(c,mode).reason==FireReason::NoTarget,"Hip trigger cannot reuse an ADS box");
        mode.box.continuous_hip=true;
        ++mode.box.sequence;check(!gate.step(c,mode).press,"Hip mode starts a new confirmation");
        ++mode.box.sequence;check(gate.step(c,mode).press,"Hip mode can request a press");
        mode.armed=false;check(!gate.step(c,mode).press,"Turning off hip tracking releases fire immediately");
        mode.armed=true;mode.continuous_hip=false;
        check(gate.step(c,mode).reason==FireReason::NoTarget,"ADS trigger cannot reuse a hip box");
        mode.continuous_hip=true;
        AutoFireConfig observe=c;observe.observe_only=true;
        ++mode.box.sequence;gate.step(observe,mode);
        ++mode.box.sequence;auto observed=gate.step(observe,mode);
        check(observed.would_fire&&!observed.press,"Hip observe mode never emits a button");
        AutoFireConfig ads_only=c;ads_only.hip_enabled=false;
        ++mode.box.sequence;
        check(gate.step(ads_only,mode).reason==FireReason::Disarmed,"Hip-only switch blocks fire without changing tracking");
        mode.continuous_hip=mode.box.continuous_hip=false;
        ++mode.box.sequence;gate.step(ads_only,mode);
        ++mode.box.sequence;check(gate.step(ads_only,mode).press,"Hip-only switch preserves ADS fire");
    }
    auto reject=[&](FireReason reason){AutoFire t;f.box.sequence+=1;t.step(c,f);f.box.sequence+=1;
        auto result=t.step(c,f);check(!result.press&&result.reason==reason,"Invalid geometry or eligibility rejects automatic output");};
    f.valid=false;reject(FireReason::NoTarget);f.valid=true;
    f.age_ms=40;reject(FireReason::Stale);f.age_ms=-1;reject(FireReason::Stale);f.age_ms=0;
    f.box.confidence=.69f;reject(FireReason::Confidence);f.box.confidence=.9f;
    f.box.enemy=false;reject(FireReason::Class);f.box.ai=true;reject(FireReason::Class);
    c.allow_ai=true;a=AutoFire{};++f.box.sequence;a.step(c,f);++f.box.sequence;
    check(a.step(c,f).press,"AI can fire only with the explicit class opt-in");
    f.box.enemy=true;f.box.ai=false;c.allow_ai=false;
    f.box.cx=f.box.aim_x=7.5f;reject(FireReason::Alignment);f.box.cx=f.box.aim_x=0;
    f.shift_x=7.5f;reject(FireReason::Alignment);f.shift_x=0;
    f.box.sigma_x=6;reject(FireReason::Alignment);f.box.sigma_x=.5f;
    f.shift_y=std::numeric_limits<float>::quiet_NaN();reject(FireReason::Alignment);f.shift_y=0;
    {
        AutoFire gate;
        AutoFireConfig single=c;single.confirm_frames=1;
        FireFrame shifted=f;
        shifted.box.cy=shifted.box.aim_y=-25;
        check(!gate.step(single,shifted).press,"An off-centre target cannot fire without an impact reference");
        shifted.reference_y=-25;
        check(gate.step(single,shifted).press,"Observed and predicted fire checks use the impact reference");
        shifted.shift_y=12;
        check(!gate.step(single,shifted).press,"Impact reference still requires predicted alignment");
    }
    a=AutoFire{};++f.box.sequence;a.step(c,f);++f.box.sequence;check(a.step(c,f).press,"Aligned detector and predicted boxes confirm");
    ++f.epoch;++f.box.sequence;check(!a.step(c,f).press,"Identity changes clear confirmation");
    f.box.sequence+=2;check(!a.step(c,f).press,"Skipped frames do not count as consecutive confirmation");
    ++f.box.sequence;c.observe_only=true;auto observed=a.step(c,f);
    check(observed.would_fire&&!observed.press,"Observe mode reports a trigger without an output button");
    c.enabled=false;check(!a.step(c,f).would_fire,"Disabled mode never triggers");
    c.enabled=true;c.confirm_frames=0;check(!a.step(c,f).would_fire,"A zero-frame configuration is rejected");
    c.confirm_frames=2;c.inset=std::numeric_limits<float>::quiet_NaN();
    check(!a.step(c,f).would_fire,"A non-finite configuration fails closed");c.inset=.1f;
    f.box.sigma_x=std::numeric_limits<float>::quiet_NaN();
    check(!a.step(c,f).would_fire,"Unknown geometric uncertainty fails closed");f.box.sigma_x=.5f;
    check(fire_buttons(0,true)==1,"Synthetic fire adds only the left bit");
    check(fire_buttons(7,false)==7,"Cancelling synthetic fire preserves physical buttons");
    check(fire_buttons(2,true)==3,"Physical ADS remains present while firing");
    check(fire_buttons(0,false)==0,"Releasing both button sources clears left");
    HidButtonState out;out.request(3,true);out.written(false);
    check(out.accepted()==0&&!out.automatic_accepted(),"Back-pressure cannot acknowledge an unsent press");
    out.request(2,false);out.written(true);check(out.accepted()==2,"An obsolete unsent press is replaced by the latest release");
    out.request(3,true);out.written(true);check(out.automatic_accepted(),"A successful write acknowledges synthetic fire");
    out.request(2,false);out.written(false);check(out.automatic_accepted(),"A blocked release remains distinguishable from an accepted release");
    out.written(true);check(out.accepted()==2&&!out.automatic_accepted(),"A retried release clears accepted automatic state");
    out.request(3,false);out.written(true);check((out.accepted()&1)&&!out.automatic_accepted(),"A physical left hold is not labelled automatic fire");

    AutoFireConfig wide;wide.enabled=true;wide.observe_only=false;wide.inset=.05f;
    FireFrame head;head.valid=head.armed=true;head.epoch=1;head.box.sequence=1;
    head.box.enemy=true;head.box.confidence=.9f;head.box.w=24;head.box.h=60;
    head.box.sigma_x=head.box.sigma_y=.5f;
    head.box.cy=-27;head.box.aim_y=-17; // A 60px head with the user's full +10px shift.
    auto confirm=[&](FireFrame frame,const AutoFireConfig& config){
        AutoFire lock;lock.step(config,frame);++frame.box.sequence;return lock.step(config,frame).press;
    };
    check(confirm(head,wide),"The lower fire region follows the actual ten-pixel head offset");
    head.box.aim_y=head.box.cy;
    check(!confirm(head,wide),"A zero-offset head retains the centred fire region");
    head.box.aim_y=-17;head.shift_y=5;
    check(confirm(head,wide),"Observed and projected aim-centred regions agree");
    head.shift_y=-3;
    check(!confirm(head,wide),"Projected geometry cannot extend fire beyond the detected head");
    head.shift_y=0;head.box.cy=-29.5f;head.box.aim_y=-19.5f;
    check(!confirm(head,wide),"The offset window is clipped by the actual box uncertainty margin");
    head.box.cy=-31;head.box.aim_y=-21;
    check(!confirm(head,wide),"A shifted aim point never authorizes pixels outside the actual detection");
    head.box.cy=head.box.aim_y=0;head.box.w=head.box.h=20;
    head.box.cx=head.box.aim_x=7.5f;
    check(confirm(head,wide),"Five-percent inset admits a wider valid interior than ten percent");
    wide.inset=.1f;check(!confirm(head,wide),"Ten-percent inset retains the tighter operator preference");
    wide.inset=.05f;head.box.cx=head.box.aim_x=0;head.box.w=8;head.box.h=10;
    head.box.sigma_x=head.box.sigma_y=.2f;
    check(confirm(head,wide),"Tiny heads use the published zero-shift aim point");
    head.box.aim_y=std::numeric_limits<float>::quiet_NaN();
    check(!confirm(head,wide),"A non-finite aim point fails closed");

    FireFrame current;current.valid=current.armed=true;current.epoch=1;current.box.sequence=1;
    current.box.enemy=true;current.box.confidence=.9f;current.box.w=current.box.h=40;
    current.box.sigma_x=current.box.sigma_y=.5f;
    AutoFireConfig one;one.enabled=true;one.observe_only=false;one.confirm_frames=1;one.inset=.05f;
    AutoFire quick;
    check(quick.step(one,current).press,"One valid observation can trigger without waiting for another frame");
    current.box.cx=current.box.aim_x=30;current.observed_shift_x=current.shift_x=-30;
    quick=AutoFire{};
    check(quick.step(one,current).press,"Accepted camera motion aligns an old observation with the current reticle");
    AutoFireConfig two=one;two.confirm_frames=2;
    check(confirm(current,two),"Camera correction also applies to conservative two-frame confirmation");
    current.observed_shift_x=0;quick=AutoFire{};
    check(!quick.step(one,current).press,"A predicted hit without accepted camera correction is insufficient");
    current.velocity_trusted=true;quick=AutoFire{};
    check(quick.step(one,current).press,"Trusted moving velocity allows immediate predicted-position fire");
    current.observed_shift_y=30;quick=AutoFire{};
    check(!quick.step(one,current).press,"Trusted horizontal velocity still enforces observed Y alignment");
    current.observed_shift_y=0;
    current.velocity_trusted=false;
    current.observed_shift_x=-30;current.shift_x=0;quick=AutoFire{};
    check(!quick.step(one,current).press,"Current-view alignment cannot bypass the projected detection bound");
    current.shift_x=-30;current.observed_shift_y=std::numeric_limits<float>::quiet_NaN();quick=AutoFire{};
    check(!quick.step(one,current).press,"Invalid camera correction fails closed");
    current.observed_shift_y=0;current.age_ms=40;quick=AutoFire{};
    check(!quick.step(one,current).press,"Single-frame mode preserves the observation age limit");
    current.age_ms=0;one.observe_only=true;quick=AutoFire{};auto prediction=quick.step(one,current);
    check(prediction.would_fire&&!prediction.press,"Quick observe mode never emits a button");

    FireFrame range;range.valid=range.armed=true;range.epoch=1;range.box.sequence=1;
    range.box.enemy=true;range.box.confidence=.9f;range.box.w=20;range.box.h=40;
    AutoFireConfig expand;expand.enabled=true;expand.observe_only=false;expand.confirm_frames=1;
    expand.inset=.05f;expand.body_scale=2;
    auto fires=[&](){AutoFire gate;return gate.step(expand,range).press;};
    range.box.body=true;range.box.cx=range.box.aim_x=17.99f;
    range.box.cy=range.box.aim_y=35.99f;
    check(fires(),"Body2 doubles width and height beyond the original detection clip");
    range.box.cx=range.box.aim_x=18.01f;check(!fires(),"Body2 keeps the doubled X boundary");
    range.box.cx=range.box.aim_x=17.99f;range.box.cy=range.box.aim_y=36.01f;
    check(!fires(),"Body2 keeps the doubled Y boundary");
    range.box.cy=range.box.aim_y=0;range.box.body=false;
    check(!fires(),"Body scale never enlarges head targets");
    range.box.enemy=false;range.box.ai=true;expand.allow_ai=true;
    check(!fires(),"AI opt-in does not inherit the body scale");
    range.box.enemy=true;range.box.ai=false;expand.inset=-.25f;
    range.box.cx=range.box.aim_x=14.99f;
    check(fires(),"Negative inset admits pixels outside the original detector box");
    range.box.cx=range.box.aim_x=15.01f;check(!fires(),"Signed expansion remains bounded");
    range.box.body=true;range.box.cx=range.box.aim_x=29.99f;
    check(fires(),"Body multiplier composes with signed inset");
    range.observed_shift_x=1;check(!fires(),"Observed geometry must stay inside the expanded region");
    range.observed_shift_x=0;range.shift_x=1;check(!fires(),"Projected geometry must stay inside the expanded region");
    range.shift_x=0;range.box.sigma_x=.1f;
    check(!fires(),"Expansion retains the uncertainty guard");
    range.box.sigma_x=0;range.armed=false;check(!fires(),"Expanded windows still require an active trigger");
    range.armed=true;range.age_ms=40;check(!fires(),"Expanded windows still reject stale frames");
    range.age_ms=0;range.box.enemy=false;check(!fires(),"Expansion cannot grant a disallowed class");
    range.box.enemy=true;expand.observe_only=true;
    check(!fires(),"Expanded observe mode never presses the mouse");expand.observe_only=false;
    for(float inset:{-1.01f,.46f,std::numeric_limits<float>::quiet_NaN()}){
        expand.inset=inset;check(!fires(),"Out-of-range or nonfinite inset fails closed");
    }
    expand.inset=0;
    for(float scale:{.09f,4.01f,std::numeric_limits<float>::infinity()}){
        expand.body_scale=scale;check(!fires(),"Out-of-range or nonfinite body scale fails closed");
    }
    range.box.cx=range.box.aim_x=0;
    for(float inset:{-1.f,.45f})for(float scale:{.1f,4.f}){
        expand.inset=inset;expand.body_scale=scale;check(fires(),"Inclusive range limits accept valid centred geometry");
    }
}
