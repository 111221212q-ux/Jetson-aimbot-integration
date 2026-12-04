#include "core/recoil.h"
#include "io/tagged_hid_motion.h"
#include "io/weapon_slots.h"
#include <cassert>
#include <iostream>
#include <random>
int main(){
    const auto at=[](int ms){return std::chrono::steady_clock::time_point{}+std::chrono::milliseconds(ms);};
    for(int primary:{0,1}){
        WeaponSlotSelection selection(primary);
        assert(selection.active()==primary&&!selection.waiting(true));
        assert(!selection.update(true,false,at(1))); // Both side buttons or assistance off.
        assert(!selection.update(true,true,at(2)));  // A held button cannot create another edge.
        assert(!selection.update(false,true,at(3)));
        assert(selection.update(true,true,at(4))&&selection.active()==2&&selection.waiting(true));
        assert(!selection.waiting(false)&&!selection.waiting(true));
        assert(!selection.update(true,true,at(20003))&&selection.active()==2);
        assert(selection.update(true,true,at(20004))&&selection.active()==primary&&selection.waiting(true));
        assert(!selection.update(false,true,at(20005)));
        assert(selection.update(true,true,at(20006)));
        assert(!selection.update(false,true,at(21000)));
        assert(!selection.update(true,true,at(39000))&&selection.active()==2);
        assert(!selection.update(false,true,at(39001)));
        assert(!selection.update(false,true,at(58999))&&selection.active()==2);
        assert(selection.update(false,true,at(59000))&&selection.active()==primary);
    }
    auto c=RecoilConfig::parse("NRC1 0 100 3 0 0 -1 3 -2 6 -3 9");
    {
        Recoil hip;
        int total_y=0;
        for(int t=0;t<100;++t)
            total_y+=hip.step(c,t,true,recoil_view_active(false,true,true,true),true).dy;
        assert(total_y>0);
        const auto hip_off=hip.step(c,100,true,recoil_view_active(false,false,true,true),true);
        assert(!hip_off.active&&!hip_off.dx&&!hip_off.dy);
        assert(!hip.step(c,101,true,recoil_view_active(false,true,false,true),false).active);
        assert(!hip.step(c,102,true,recoil_view_active(false,true,true,false),true).active);
        assert(!recoil_view_active(false,false,true,true));
        assert(!recoil_view_active(false,true,false,true));
        assert(recoil_view_active(true,false,false,false));
    }
    Recoil machine;int x=0,y=0;
    for(int t=0;t<=300;++t){auto d=machine.step(c,t,true,true,true);x+=d.dx;y+=d.dy;}
    assert(std::abs(x+3)<=1&&std::abs(y-9)<=1);
    for(int t=301;t<1000;++t){auto d=machine.step(c,t,true,true,true);assert(!d.dx&&!d.dy);}
    assert(!machine.step(c,1000,true,true,false).active);
    assert(machine.step(c,1001,true,true,true).round==1);
    auto d=machine.step(c,1011,true,false,true);assert(!d.dx&&!d.dy&&!d.active);
    d=machine.step(c,1021,true,true,true);assert(std::abs(d.dy)<=1);
    d=machine.step(c,1400,true,true,true);assert(!d.active&&std::string(d.reason)=="timing_gap");
    assert(!machine.step(c,1401,true,true,true).active);
    machine.step(c,1402,true,true,false);assert(machine.step(c,1403,true,true,true).active);
    const auto staggered=RecoilConfig::parse("NRC1 0 64 3 0 0 -8 16 -4 48 -4 96");
    for(int held_ticks:{1,12,64,65,95}){
        Recoil burst;
        int total_x=0,total_y=0;
        const int rounds=(held_ticks-1)/64+1;
        for(int t=0;t<=256;++t){
            const bool firing=t<held_ticks;
            d=burst.step(staggered,t,true,true,firing,firing);
            total_x+=d.dx;total_y+=d.dy;
            if(!firing&&t<=rounds*64){
                assert(d.active&&d.round==rounds&&std::string(d.reason)=="finishing_shot");
            }
            if(t>rounds*64)assert(!d.active&&!d.dx&&!d.dy);
        }
        assert(total_x==staggered.points[rounds].first&&total_y==staggered.points[rounds].second);
    }
    for(bool keep_ads:{false,true}){
        Recoil blocked;
        blocked.step(staggered,0,true,true,true,true);
        assert(blocked.step(staggered,16,true,true,false).dy==4);
        d=blocked.step(staggered,17,!keep_ads,keep_ads,false);
        assert(!d.active&&!d.dx&&!d.dy);
        d=blocked.step(staggered,64,true,true,false);
        assert(!d.active&&!d.dx&&!d.dy);
        assert(blocked.step(staggered,65,true,true,true,true).round==1);
    }
    Recoil manual;
    manual.step(staggered,0,true,true,true);
    d=manual.step(staggered,1,true,true,false);
    assert(!d.active&&!d.dx&&!d.dy);
    Recoil late;
    late.step(staggered,0,true,true,true,true);
    d=late.step(staggered,65,true,true,false);
    assert(!d.active&&!d.dx&&!d.dy&&std::string(d.reason)=="timing_gap");
    auto observe=c;observe.observe_only=true;Recoil monitor;
    monitor.step(observe,0,true,true,true);d=monitor.step(observe,100,true,true,true);
    assert(d.active&&!d.dx&&!d.dy&&d.requested_dy==3);
    const auto reference=RecoilConfig::parse("NRC2 0 100 3 0 0 -2 8 -4 16 -6 24");
    Recoil aim_center;
    aim_center.step(reference,0,true,true,true);
    d=aim_center.step(reference,50,true,true,true);
    assert(d.active&&d.reference.x==1&&d.reference.y==-4);
    assert(!d.dx&&!d.dy&&!d.requested_dx&&!d.requested_dy);
    d=aim_center.step(reference,51,true,false,true);
    assert(!d.active&&!d.reference.x&&!d.reference.y);
    d=aim_center.step(reference,52,true,true,false);
    assert(!d.active&&!d.reference.x&&!d.reference.y);
    aim_center.step(reference,53,true,true,true);
    d=aim_center.step(reference,154,true,true,true);
    assert(!d.active&&!d.reference.x&&!d.reference.y);
    auto quiet=reference;quiet.observe_only=true;Recoil observer;
    observer.step(quiet,0,true,true,true);
    d=observer.step(quiet,50,true,true,true);
    assert(d.active&&!d.reference.x&&!d.reference.y&&!d.dy);
    const auto combined=RecoilConfig::parse("NRC3 0 100 2 .5 .5 0 0 -4 8 -8 16");
    Recoil both;
    both.step(combined,0,true,true,true);
    d=both.step(combined,50,true,true,true);
    assert(d.dx==-2&&d.dy==4&&d.reference.x==2&&d.reference.y==-4);
    // Only part of the requested movement reached the host.
    both.accept(-1,2);
    d=both.step(combined,100,true,true,true);
    assert(d.dx==-2&&d.dy==4&&d.reference.x==3.5f&&d.reference.y==-7);
    d=both.step(combined,101,true,false,true);
    assert(!d.active&&!d.dx&&!d.dy&&!d.reference.x&&!d.reference.y);
    both.step(combined,102,true,true,false);
    both.step(combined,103,true,true,true);
    d=both.step(combined,153,true,true,true);
    assert(d.reference.x==2&&d.reference.y==-4);
    for(int percent:{0,25,100}){
        const auto adjustable=RecoilConfig::parse("NRC4 0 100 2 .5 .5 "+
            std::to_string(percent)+" 0 0 -4 8 -8 16");
        Recoil mixed;
        mixed.step(adjustable,0,true,true,true);
        d=mixed.step(adjustable,50,true,true,true);
        assert(d.dx==-4*percent/100&&d.dy==8*percent/100);
        mixed.accept(d.dx,d.dy);
        d=mixed.step(adjustable,50,true,true,true);
        assert(!d.dx&&!d.dy);
        assert(d.reference.x==2*(100-percent)/100.f&&d.reference.y==-4*(100-percent)/100.f);
    }
    for(bool physical:{false,true})for(bool requested:{false,true})for(bool accepted:{false,true})
        assert(recoil_firing(physical,requested,accepted)==(physical||(requested&&accepted)));
    assert(!recoil_firing(false,true,false));assert(!recoil_firing(false,false,true));
    const auto grouped=RecoilConfig::parse(
        "NRC5 NRC1 0 40 7 3 0 0 0 40 100 0 80 0 0 120 0 0 160 120 0 200 0 0 240 0 0 280 120");
    for(int released_at:{1,101,0,330,900}){
        Recoil burst;
        int total=0;
        for(int t=0;t<=1000;++t){
            d=burst.step(grouped,t,true,true,t<released_at);
            total+=d.dy;
            if(t<100||(t>220&&t<=340)||(t>460&&t<=580))assert(!d.dy);
        }
        assert(total==(released_at<=100?0:released_at<340?120:280));
    }
    Recoil repress;
    int total=0;
    for(int t=0;t<500;++t){
        d=repress.step(grouped,t,true,true,t<=110||(t>=300&&t<360));
        total+=d.dy;
        if(t>220&&t<=340)assert(!d.dy);
    }
    assert(total==240);
    Recoil lost_ads;
    for(int t=0;t<200;++t){
        d=lost_ads.step(grouped,t,true,t!=115,true);
        if(t>=115)assert(!d.active&&!d.dy);
    }
    lost_ads.step(grouped,200,true,true,false);
    assert(lost_ads.step(grouped,201,true,true,true).round==0);
    for(auto text:{"NRC1 0 0 1 0 0 1 1","NRC1 2 100 1 0 0 1 1","NRC1 0 100 1 1 0 1 1",
                  "NRC1 0 100 1 0 0 nan 1","NRC1 0 100 1 0 0 1 1 junk","NRC1 0 100 501",
                  "NRC4 0 100 1 .5 .5 -1 0 0 -4 8","NRC4 0 100 1 .5 .5 101 0 0 -4 8",
                  "NRC4 0 100 1 .5 .5 nan 0 0 -4 8",
                  "NRC5 NRC1 0 40 2 1 0 0 0 20 0 0 40 0",
                  "NRC5 NRC1 0 40 2 3 0 0 0 20 0 0 40 100",
                  "NRC5 NRC1 0 40 2 3 0 0 0 20 -1 0 40 0"}){
        bool failed=false;try{RecoilConfig::parse(text);}catch(const std::invalid_argument&){failed=true;}assert(failed);
    }
    std::mt19937 random(123);
    for(int i=0;i<10000;++i){
        int n=int(random()%65535)-32767,r=int(random()%65535)-32767;TaggedHidAxis axis;axis.add(n,r);
        const auto a=axis.peek(),b=axis.peek();assert(a.normal==b.normal&&a.recoil==b.recoil);
        int got_n=0,got_r=0,packets=0;
        while(axis.pending()){
            auto part=axis.peek();assert(std::abs(part.total())<=127);
            got_n+=part.normal;got_r+=part.recoil;axis.commit(part);assert(++packets<=1024);
        }
        assert(got_n==n&&got_r==r);
    }
    TaggedHidAxis busy;busy.add(200,100);auto waiting=busy.peek();
    assert(busy.normal==200&&busy.recoil==100); // Endpoint busy: no commit.
    busy.cancel_recoil();assert(busy.normal==200&&!busy.recoil);
    auto next=busy.peek();assert(next.normal==127&&next.recoil==0);
    std::cout<<"Recoil trigger/ADS/accepted-auto/release/magazine/jitter/observe/parser and 10000 tagged HID cases passed\n";
}
