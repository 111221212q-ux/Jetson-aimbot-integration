#include <iostream>
#include "auto_fire_cases.h"
#include "core/cs2_faction.h"
int main(){
    int total=0,failed=0;
    auto check=[&](bool ok,const char* message){++total;if(!ok){++failed;std::cerr<<"FAIL "<<message<<'\n';}};
    auto_fire_cases(check);
    Cs2FactionClasses factions;
    check(factions.parse("2 1 4 3")&&factions.fits(5)&&!factions.fits(4),"CS2 raw model IDs");
    check(factions.accepts(4,true)&&factions.accepts(3,true)&&factions.body(true)==3&&
          factions.accepts(2,false)&&factions.accepts(1,false)&&factions.body(false)==1&&
          !factions.accepts(2,true)&&!factions.accepts(4,false),"CS2 faction filter");
    check(!factions.parse("2 2 4 3")&&!factions.parse("0 1 2 -1"),"Reject invalid CS2 faction IDs");
    Cs2FactionButton button;
    check(!button.update(true,true)&&!button.update(true,true)&&button.update(false,true)&&
          !button.update(false,true),"CS2 switch once on release");
    check(!button.update(true,true)&&!button.update(true,false)&&!button.update(true,true)&&
          !button.update(false,true),"CS2 calibration chord cancels a pending click");
    check(!button.update(true,false)&&!button.update(false,true),"CS2 passthrough click never switches");
    std::cout<<total<<" assertions, "<<failed<<" failures\n";
    return failed?1:0;
}
