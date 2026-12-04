#pragma once
#include <algorithm>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cerrno>
#include <iostream>
#include <mutex>
#include <string>
#include <thread>
#include <vector>
#include <arpa/inet.h>
#include <fcntl.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <sys/socket.h>
#include <unistd.h>
#include <opencv2/core.hpp>
#include <zlib.h>
#include <zstd.h>
#include "io/pc_protocol.h"
#include "io/pc_filter.h"
#include "io/pc_decode.h"
#include "io/pc_crc32.h"
#include "core/source_fresh.h"

struct PcFrameMeta {
    SourceStamp source;
    uint64_t sequence=0;
    int64_t capture_us=0,received_us=0;
    double decode_ms=0;
    uint32_t uncertainty_us=0,crc=0;
};
inline int64_t pc_steady_us(){
    return std::chrono::duration_cast<std::chrono::microseconds>(
        std::chrono::steady_clock::now().time_since_epoch()).count();
}

// One immutable latest frame, independent of inference. ACK commits a validated
// decoder base even when its source timestamp is too old to publish. I/O is
// bounded; a stream epoch invalidates any outstanding target on disconnect.
class PcFrameReader {
    std::atomic<bool>& running_;
    std::atomic<uint64_t>& epoch_;
    int64_t max_age_us_;
    std::string peer_;
    uint32_t expected_game_=0;
    std::atomic<bool> connected_{false};
    std::atomic<bool> stopping_{false};
    int listener_=-1,client_=-1;
    std::mutex sockets_,mutex_;
    std::condition_variable ready_;
    std::thread worker_;
    cv::Mat latest_;
    PcFrameMeta meta_;
    uint64_t publication_=0,consumed_=0;
    uint32_t desktop_w_=0,desktop_h_=0;
    uint32_t wire_=640,crop_=640;
    std::atomic<uint64_t> received_{0},published_{0},dropped_{0},expired_{0};
    std::atomic<uint64_t> bytes_{0},errors_{0},crc_errors_{0};
    bool active()const{return running_.load()&&!stopping_.load();}
    bool transfer(int fd,void* bytes,size_t length,bool writing,int64_t deadline=0){
        auto* p=static_cast<uint8_t*>(bytes);size_t done=0;
        // A one-second protocol I/O bound is independent of target freshness.
        if(!deadline)deadline=pc_steady_us()+1000000;
        while(done<length&&active()){
            if(pc_steady_us()>deadline)return false;
            pollfd wait{fd,short(writing?POLLOUT:POLLIN),0};
            int result=poll(&wait,1,100);
            if(result<0){if(errno==EINTR)continue;return false;}
            if(!result)continue;
            if(wait.revents&(POLLERR|POLLNVAL))return false;
            ssize_t count=writing?send(fd,p+done,length-done,MSG_NOSIGNAL):recv(fd,p+done,length-done,0);
            if(count<0){if(errno==EINTR||errno==EAGAIN||errno==EWOULDBLOCK)continue;return false;}
            if(count==0)return false;
            done+=size_t(count);
        }
        return done==length;
    }
    bool read_header(int fd,pc_input::Header& h){
        std::array<uint8_t,pc_input::header_size> b;
        return transfer(fd,b.data(),b.size(),false)&&pc_input::unpack(b.data(),b.size(),h);
    }
    bool write_header(int fd,const pc_input::Header& h){
        auto b=pc_input::pack(h);return transfer(fd,b.data(),b.size(),true);
    }
    bool session(int fd,ZSTD_DCtx* decoder,PcStripeDecoder& stripes,uint64_t session_epoch){
        using namespace pc_input;
        const uint32_t width=wire_,height=wire_;
        const size_t raw_size=size_t(wire_)*wire_*3;
        Header h;bool hello=false;int64_t session_offset=0;uint32_t session_uncertainty=0;
        auto negotiate=[&](Header& request){
            if(request.version!=version_for(wire_,crop_)||(request.version==2&&(request.aux1!=crop_||request.aux2!=0))||
               request.width!=width||request.height!=height||request.desktop_width!=desktop_w_||
               request.desktop_height!=desktop_h_||request.uncertainty_us>10000)return false;
            if(expected_game_&&((request.flags>>8)!=expected_game_||!(request.flags&1)||(request.flags&4)))return false;
            session_offset=request.clock_offset_us;session_uncertainty=request.uncertainty_us;
            request.kind=Ack;request.aux1=int64_t(session_epoch);request.aux2=max_age_us_;
            bool accepted=write_header(fd,request);if(accepted)connected_=true;return accepted;
        };
        // Bound negotiation messages; capture period is irrelevant before HELLO.
        for(int message=0;message<17&&active();++message){
            if(!read_header(fd,h)||h.payload_len!=0)return false;
            int64_t received_at=pc_steady_us();
            if(h.kind==Ping){
                h.kind=Pong;h.aux1=received_at;h.aux2=pc_steady_us();
                if(!write_header(fd,h))return false;
            }else if(h.kind==Hello){
                if(!negotiate(h))return false;
                hello=true;break;
            }else return false;
        }
        if(!hello)return false;
        cv::Mat base;uint64_t base_sequence=0,previous=0;int sync_pings=0;
        const size_t payload_bound=16+4*ZSTD_compressBound(raw_size/4);
        while(active()){
            if(!read_header(fd,h))return true;
            int64_t received_at=pc_steady_us();
            if(h.kind==Status&&h.payload_len==0)return true;
            if(h.kind==Ping&&h.payload_len==0){
                if(++sync_pings>16)return false;
                h.kind=Pong;h.aux1=received_at;h.aux2=pc_steady_us();
                if(!write_header(fd,h))return true;
                continue;
            }
            if(h.kind==Hello&&h.payload_len==0&&sync_pings>0){
                if(!negotiate(h))return false;
                sync_pings=0;continue;
            }
            if(h.clock_offset_us!=session_offset||h.uncertainty_us!=session_uncertainty||
               !frame_shape(h,desktop_w_,desktop_h_,previous,base_sequence,payload_bound,wire_,crop_))return false;
            int64_t captured_at=0;
            if(!mapped_capture(h,captured_at))return false;
            // A small apparent future time is permitted only within the measured
            // clock-sync uncertainty; it is never treated as a newer capture.
            if(captured_at>received_at&&uint64_t(captured_at-received_at)>h.uncertainty_us)return false;
            if(captured_at>std::numeric_limits<int64_t>::max()-max_age_us_)return false;
            auto begin=std::chrono::steady_clock::now();
            const size_t nv12_size=size_t(wire_)*wire_*3/2;
            const size_t frame_bytes=(h.codec==RawNv12)?nv12_size:raw_size;
            cv::Mat image=(h.codec==RawNv12)?cv::Mat(height*3/2,width,CV_8UC1):cv::Mat(height,width,CV_8UC3);
            if(h.codec==Raw||h.codec==RawNv12){
                if(h.payload_len!=frame_bytes)return false;
                if(!transfer(fd,image.data,frame_bytes,false))return true;
                begin=std::chrono::steady_clock::now();
            }else if(h.codec==ZstdFilter4){
                // Keep one I/O deadline for the entire payload, including partial reads.
                const int64_t deadline=pc_steady_us()+1000000;
                bool received=true;
                auto read=[&](void* data,size_t length){
                    received=transfer(fd,data,length,false,deadline);
                    if(received)begin=std::chrono::steady_clock::now();
                    return received;
                };
                if(!stripes.read_decode(h.payload_len,image.data,read))return !received;
            }else{
                std::vector<uint8_t> compressed(h.payload_len);
                if(!transfer(fd,compressed.data(),compressed.size(),false))return true;
                begin=std::chrono::steady_clock::now();
                {
                    if(ZSTD_getFrameContentSize(compressed.data(),compressed.size())!=raw_size)return false;
                    size_t count=ZSTD_decompressDCtx(decoder,image.data,raw_size,compressed.data(),compressed.size());
                    if(ZSTD_isError(count)||count!=raw_size)return false;
                    if(h.codec==ZstdFilter){cv::Mat decoded_image(height,width,CV_8UC3);
                        pc_filter_decode(image.data,decoded_image.data,int(wire_),int(wire_));image=decoded_image;}
                    if(h.codec==ZstdXor){
                        if(base.empty()||base.total()*base.elemSize()!=raw_size)return false;
                        // Hoist Mat pointers: byte writes must not inhibit vectorization
                        // by appearing to alias Mat's pointer fields on every element.
                        auto* destination=image.data;const auto* previous_data=base.data;
                        for(size_t i=0;i<raw_size;++i)destination[i]^=previous_data[i];
                    }
                }
            }
            uint32_t crc=pc_crc32(image.data,frame_bytes);
            if(crc!=h.crc){++crc_errors_;return false;}
            // The base advances before ACK even if this intact frame is stale.
            base=image;base_sequence=h.sequence;previous=h.sequence;
            ++received_;bytes_+=h.payload_len;
            int64_t completed_at=pc_steady_us();
            bool fresh=completed_at>=captured_at-int64_t(h.uncertainty_us)&&
                completed_at-captured_at<max_age_us_&&epoch_.load()==session_epoch;
            if(fresh){
                PcFrameMeta meta;
                meta.source={session_epoch,captured_at+max_age_us_};
                meta.capture_us=captured_at;meta.received_us=received_at;meta.sequence=h.sequence;
                meta.decode_ms=std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-begin).count();
                meta.uncertainty_us=h.uncertainty_us;meta.crc=crc;
                {
                    std::lock_guard<std::mutex> lock(mutex_);
                    if(publication_>consumed_)++dropped_;
                    latest_=image;meta_=meta;++publication_;
                }
                ++published_;ready_.notify_one();
            }else ++expired_;
            Header ack;ack.kind=Ack;ack.version=h.version;ack.sequence=h.sequence;ack.crc=crc;
            ack.send_us=h.send_us;ack.aux1=received_at;ack.aux2=pc_steady_us();
            ack.flags=decoded_flag|(fresh?published_flag:0);
            if(!write_header(fd,ack))return true;
        }
        return true;
    }
public:
    PcFrameReader(std::atomic<bool>& running,std::atomic<uint64_t>& epoch,
                  double max_age_ms,std::string peer="192.168.55.100",uint32_t expected_game=0):
        running_(running),epoch_(epoch),max_age_us_(int64_t(max_age_ms*1000)),peer_(std::move(peer)),expected_game_(expected_game){}
    ~PcFrameReader(){close();}
    bool open(const std::string& address,uint16_t port,uint32_t desktop_w,uint32_t desktop_h,
              uint32_t wire=640,uint32_t crop=640){
        if(listener_>=0||max_age_us_<=0||!pc_input::geometry(wire,crop)||desktop_w<crop||desktop_h<crop)return false;
        desktop_w_=desktop_w;desktop_h_=desktop_h;
        wire_=wire;crop_=crop;
        listener_=socket(AF_INET,SOCK_STREAM|SOCK_NONBLOCK|SOCK_CLOEXEC,0);
        if(listener_<0)return false;
        int reuse=1;setsockopt(listener_,SOL_SOCKET,SO_REUSEADDR,&reuse,sizeof(reuse));
        sockaddr_in local{};local.sin_family=AF_INET;local.sin_port=htons(port);
        if(inet_pton(AF_INET,address.c_str(),&local.sin_addr)!=1||
           bind(listener_,reinterpret_cast<sockaddr*>(&local),sizeof(local))||listen(listener_,1)){
            ::close(listener_);listener_=-1;return false;
        }
        ++epoch_;
        worker_=std::thread([this]{
            PcStripeDecoder stripes{int(wire_)};
            ZSTD_DCtx* decoder=ZSTD_createDCtx();
            if(!decoder){++errors_;return;}
            // The next power-of-two window containing one native640BGR frame.
            int window_log=0;for(size_t n=1;n<size_t(wire_)*wire_*3;n<<=1)++window_log;
            if(ZSTD_isError(ZSTD_DCtx_setParameter(decoder,ZSTD_d_windowLogMax,window_log))){
                ++errors_;ZSTD_freeDCtx(decoder);return;
            }
            while(active()){
                pollfd wait{listener_,POLLIN,0};int polled=poll(&wait,1,100);
                if(polled<=0)continue;
                sockaddr_in remote{};socklen_t length=sizeof(remote);
                int fd=accept4(listener_,reinterpret_cast<sockaddr*>(&remote),&length,SOCK_NONBLOCK|SOCK_CLOEXEC);
                if(fd<0)continue;
                char address[INET_ADDRSTRLEN]{};inet_ntop(AF_INET,&remote.sin_addr,address,sizeof(address));
                if(peer_!=address){::close(fd);continue;}
                int no_delay=1;setsockopt(fd,IPPROTO_TCP,TCP_NODELAY,&no_delay,sizeof(no_delay));
                {std::lock_guard<std::mutex> lock(sockets_);client_=fd;}
                uint64_t session_epoch=++epoch_;
                bool valid=false;
                try{valid=session(fd,decoder,stripes,session_epoch);}catch(const std::exception&){valid=false;}
                if(!valid){++errors_;std::cerr<<"[PC INPUT] invalid frame/session rejected\n";}
                connected_=false;++epoch_;
                {std::lock_guard<std::mutex> lock(mutex_);latest_.release();consumed_=publication_;}
                ready_.notify_all();
                {std::lock_guard<std::mutex> lock(sockets_);client_=-1;::close(fd);}
            }
            ZSTD_freeDCtx(decoder);
        });
        return true;
    }
    bool read(cv::Mat& image,PcFrameMeta& meta){
        std::unique_lock<std::mutex> lock(mutex_);
        ready_.wait_for(lock,std::chrono::milliseconds(20),[this]{return publication_>consumed_||!active();});
        if(publication_<=consumed_||!active()||latest_.empty())return false;
        consumed_=publication_;meta=meta_;
        if(!source_fresh(meta.source,epoch_.load(),pc_steady_us()))return false;
        image=latest_;return true;
    }
    uint64_t received()const{return received_.load();}
    uint64_t published()const{return published_.load();}
    uint64_t dropped()const{return dropped_.load();}
    uint64_t expired()const{return expired_.load();}
    uint64_t bytes()const{return bytes_.load();}
    uint64_t errors()const{return errors_.load();}
    uint64_t crc_errors()const{return crc_errors_.load();}
    bool connected()const{return connected_.load();}
    void close(){
        stopping_=true;++epoch_;ready_.notify_all();
        {std::lock_guard<std::mutex> lock(sockets_);if(client_>=0)shutdown(client_,SHUT_RDWR);}
        if(listener_>=0)shutdown(listener_,SHUT_RDWR);
        if(worker_.joinable())worker_.join();
        if(listener_>=0){::close(listener_);listener_=-1;}
    }
};
