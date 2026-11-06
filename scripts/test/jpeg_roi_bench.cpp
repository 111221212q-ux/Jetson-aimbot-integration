#include <algorithm>
#include <chrono>
#include <iostream>
#include <vector>
#include <opencv2/videoio.hpp>
#include "core/jpeg_roi.h"
using Clock=std::chrono::steady_clock;
static double ms(Clock::time_point a,Clock::time_point b){return std::chrono::duration<double,std::milli>(a-b).count();}
static void stats(const char* label,std::vector<double> v){
    std::sort(v.begin(),v.end());std::cout<<label<<" p50="<<v[v.size()/2]<<" p95="<<v[size_t(.95*(v.size()-1))]<<" max="<<v.back()<<"\n";
}
int main(){
    cv::VideoCapture cap("v4l2src device=/dev/video0 ! image/jpeg,width=1920,height=1080,framerate=50/1 ! appsink drop=true max-buffers=1 sync=false",cv::CAP_GSTREAMER);
    if(!cap.isOpened())return 1;
    JpegRoiDecoder full,roi;
    cv::Mat encoded,a,b;std::vector<double> full_ms,roi_ms;double max_difference=0,mean_difference=0;
    auto start=Clock::now();
    for(int i=0;i<220;++i){
        if(!cap.read(encoded)||encoded.type()!=CV_8UC1||encoded.rows!=1)return 2;
        if(i<20)continue; // Stream-on can begin with an incomplete UVC frame.
        auto t=Clock::now();
        if(!full.decode(encoded.data,encoded.total(),1920,1080,{0,0,1920,1080},a)){
            std::cerr<<"Full decode failed: "<<full.error()<<" bytes="<<encoded.total()<<"\n";return 3;}
        auto middle=Clock::now();
        if(!roi.decode(encoded.data,encoded.total(),1920,1080,{640,220,640,640},b)){
            std::cerr<<"ROI decode failed: "<<roi.error()<<"\n";return 4;}
        auto end=Clock::now();
        if(i>=20){full_ms.push_back(ms(middle,t));roi_ms.push_back(ms(end,middle));}
        if(i==21){
            cv::Mat expected=a(cv::Rect(640,220,640,640));
            max_difference=cv::norm(expected,b,cv::NORM_INF);
            mean_difference=cv::norm(expected,b,cv::NORM_L1)/double(b.total()*3);
        }
    }
    stats("full_decode_ms",full_ms);stats("roi_decode_ms",roi_ms);
    std::cout<<"crop_pixel_max="<<max_difference<<" mean="<<mean_difference<<" fps="<<220000/ms(Clock::now(),start)<<"\n";
    return 0;
}
