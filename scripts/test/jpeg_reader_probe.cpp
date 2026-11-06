// A deliberately slow consumer must receive recent frames, not a growing FIFO.
#include <iostream>
#include "io/jpeg_reader.h"
int main(){
    std::atomic<bool> running{true};
    JpegRoiReader source(running,200);
    if(!source.open("v4l2src device=/dev/video0 ! image/jpeg,width=1920,height=1080,framerate=50/1 ! appsink max-buffers=1 drop=true sync=false",1920,1080,{640,220,640,640}))return 1;
    cv::Mat image,retained;double decode=0,age=0,max_age=0;
    for(int i=0;i<60;++i){
        if(!source.read(image,decode,age)||image.cols!=640||image.rows!=640)return 2;
        if(i==0)retained=image;
        else if(retained.data==image.data)return 3;
        max_age=std::max(max_age,age);
        std::this_thread::sleep_for(std::chrono::milliseconds(50));
    }
    uint64_t dropped=source.dropped();
    auto begin=std::chrono::steady_clock::now();source.close();
    double close_ms=std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-begin).count();
    if(source.read(image,decode,age))return 4;
    JpegRoiReader invalid(running,200);
    if(!invalid.open("videotestsrc num-buffers=35 ! video/x-raw,format=BGR,width=640,height=640,framerate=50/1 ! appsink max-buffers=1 drop=false sync=false",1920,1080,{640,220,640,640}))return 6;
    if(invalid.read(image,decode,age)||!invalid.failed()||invalid.error().empty())return 7;
    invalid.close();
    std::cout<<"reads=60 max_queue_ms="<<max_age<<" overwritten="<<dropped<<" close_ms="<<close_ms<<" immutable_buffers=yes\n";
    std::cout<<"invalid_format_failure_reported=yes\n";
    return max_age<40&&dropped>20&&close_ms<1500?0:5;
}
