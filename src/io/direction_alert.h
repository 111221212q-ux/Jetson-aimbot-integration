#pragma once

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <string>

#include <arpa/inet.h>
#include <sys/socket.h>
#include <unistd.h>

inline constexpr unsigned direction_segments=9;

// Assign the center of the visible part of each box to a strip segment.
inline uint16_t direction_segment(float x,float y,float w,float h,
                                 float left,float top,float right,float bottom){
    const float x1=std::max(left,x-w*.5f), x2=std::min(right,x+w*.5f);
    if(!(x2>x1&&std::min(bottom,y+h*.5f)>std::max(top,y-h*.5f)))return 0;
    const auto segment=unsigned(((x1+x2)*.5f-left)*direction_segments/(right-left));
    return uint16_t(1u<<std::min(segment,direction_segments-1));
}

class DirectionAlert {
    int socket_=-1;
    sockaddr_in receiver_{};
    const std::string& game_;
    std::chrono::steady_clock::time_point next_{};
public:
    explicit DirectionAlert(const std::string& game):game_(game){
        if(game.empty())return;
        socket_=socket(AF_INET,SOCK_DGRAM|SOCK_NONBLOCK|SOCK_CLOEXEC,0);
        receiver_.sin_family=AF_INET;
        receiver_.sin_addr.s_addr=htonl(INADDR_LOOPBACK);
        receiver_.sin_port=htons(18806);
    }
    DirectionAlert(const DirectionAlert&)=delete;
    DirectionAlert& operator=(const DirectionAlert&)=delete;
    ~DirectionAlert(){if(socket_>=0)close(socket_);}

    bool due(std::chrono::steady_clock::time_point now){
        if(socket_<0||now<next_)return false;
        // Match the overlay's 30 Hz refresh and bound work on the inference thread.
        next_=now+std::chrono::milliseconds(33);
        return true;
    }
    void publish(uint16_t mask) const {
        send(1,mask);
    }
    void publish_hip(unsigned status) const {
        send(2,status);
    }
private:
    void send(unsigned channel,unsigned value) const {
        char packet[32];
        const int len=std::snprintf(packet,sizeof(packet),"%u %s %u",channel,game_.c_str(),value);
        if(len>0&&size_t(len)<sizeof(packet))
            sendto(socket_,packet,size_t(len),MSG_DONTWAIT,reinterpret_cast<const sockaddr*>(&receiver_),sizeof(receiver_));
    }
};
