#include <iostream>
#include "auto_fire_cases.h"
int main(){
    int total=0,failed=0;
    auto_fire_cases([&](bool ok,const char* message){++total;if(!ok){++failed;std::cerr<<"FAIL "<<message<<'\n';}});
    std::cout<<total<<" assertions, "<<failed<<" failures\n";
    return failed?1:0;
}
