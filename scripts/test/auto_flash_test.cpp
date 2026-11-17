#include "core/auto_flash.h"

#include <cassert>
#include <iostream>

int main(){
    AutoFlash flash;
    auto step=[&](uint64_t seq,int64_t now,float height,bool permitted=true,bool armed=true){
        return flash.step({seq,{},now,height},now,0,10,150,1,permitted,armed);
    };
    assert(!step(1,1000,150));
    assert(!step(2,2000,180,true,false));
    assert(step(2,2001,180));
    assert(step(2,3000,180,true,false)); // A quick left-button tap still delivers a full Mouse4 pulse.
    assert(step(3,35334,180));
    assert(!step(4,35335,180));
    assert(!step(5,40000,0));
    assert(!step(5,41000,0));
    assert(!step(6,45000,180)); // One missed detection does not rearm.
    assert(!step(7,50000,0));
    assert(!step(8,60000,0));
    assert(step(9,70000,180));
    assert(!step(9,70001,180,false)); // Passthrough, side keys or calibration cancel immediately.

    const FlashObservation network{1,{4,20000,10,1},10000,200};
    assert(!flash.step(network,11000,3,10,150,1,true,true));
    assert(!flash.step(network,20000,4,10,150,1,true,true));
    assert(!flash.step({1,{},10000,200},30000,0,10,150,1,true,true));
    assert(flash.step(network,11000,4,10,150,1,true,true));
    AutoFlash confirmation;
    auto confirm=[&](uint64_t seq,int64_t now,float height,uint64_t epoch=0){
        const FlashObservation obs{seq,{epoch,now+10000,10,1},now,height};
        return confirmation.step(obs,now,epoch,10,150,2,true,true);
    };
    assert(!confirm(1,1000,180));
    assert(!confirm(1,1001,180)); // The same result is sampled at many control ticks.
    assert(!confirm(2,2000,150));
    assert(!confirm(3,3000,180));
    assert(!confirm(5,5000,180)); // A skipped frame breaks the run.
    assert(!confirm(6,6000,180,7)); // Changing streams also breaks the run.
    assert(!confirmation.step({6,{7,7000,10,1},6000,180},7000,7,10,150,2,true,true));
    assert(!confirm(7,8000,180,7)); // Staleness clears the partial confirmation.
    assert(confirm(8,9000,180,7));
    std::cout<<"Auto flash threshold, distinct consecutive frames, pulse, rearm and freshness passed\n";
}
