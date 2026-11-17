#pragma once

#include <algorithm>
#include <array>
#include <atomic>
#include <cstdint>
#include <sstream>
#include <string>

inline std::atomic<uint64_t> g_cs2_faction{0};

struct Cs2FactionClasses {
    std::array<int,4> ids{-1,-1,-1,-1};

    bool enabled() const { return ids[0]>=0; }
    int body(bool t) const { return ids[t?3:1]; }
    bool accepts(int id,bool t) const { return id==ids[t?2:0]||id==body(t); }

    bool parse(const std::string& text){
        std::istringstream input(text);
        std::string extra;
        for(auto& id:ids)if(!(input>>id)||id<0)return false;
        auto sorted=ids;
        std::sort(sorted.begin(),sorted.end());
        return !(input>>extra)&&std::adjacent_find(sorted.begin(),sorted.end())==sorted.end();
    }
    bool fits(int count) const {
        return !enabled()||std::all_of(ids.begin(),ids.end(),[count](int id){return id<count;});
    }
};

class Cs2FactionButton {
    bool held_=false;
    bool click_=false;
public:
    bool update(bool down,bool permitted){
        const bool released=held_&&!down&&click_&&permitted;
        if(down&&!held_)click_=true;
        if(!permitted)click_=false;
        held_=down;
        return released;
    }
};
