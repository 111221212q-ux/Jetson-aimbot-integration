// Decode identical saved JPEGs through the deployed Gst full-frame path and
// the partial decoder, then preserve both ROI sequences losslessly for inference.
#include <fstream>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <opencv2/videoio.hpp>
#include "core/jpeg_roi.h"

int main(int argc,char** argv){
    if(argc!=3)return 1;
    std::string directory=argv[1],out=argv[2];
    std::string pipeline="multifilesrc location="+directory+"/frame-%03d.jpg start-index=0 stop-index=99 ! image/jpeg,width=1920,height=1080,framerate=50/1 ! jpegparse ! jpegdec ! videoconvert ! video/x-raw,format=BGR ! appsink max-buffers=1 drop=false sync=false";
    cv::VideoCapture source(pipeline,cv::CAP_GSTREAMER);
    cv::VideoWriter baseline(out+"/baseline.mkv",cv::CAP_FFMPEG,cv::VideoWriter::fourcc('F','F','V','1'),50,{640,640});
    cv::VideoWriter partial(out+"/partial.mkv",cv::CAP_FFMPEG,cv::VideoWriter::fourcc('F','F','V','1'),50,{640,640});
    if(!source.isOpened()||!baseline.isOpened()||!partial.isOpened())return 2;
    JpegRoiDecoder decoder;cv::Mat full,roi;double mean=0,maximum=0;
    for(int i=0;i<100;++i){
        if(!source.read(full)||full.cols!=1920||full.rows!=1080)return 3;
        std::ostringstream filename;filename<<directory<<"/frame-"<<std::setw(3)<<std::setfill('0')<<i<<".jpg";
        std::ifstream input(filename.str(),std::ios::binary);
        std::vector<unsigned char> bytes((std::istreambuf_iterator<char>(input)),std::istreambuf_iterator<char>());
        if(!decoder.decode(bytes.data(),bytes.size(),1920,1080,{640,220,640,640},roi))return 4;
        cv::Mat expected=full(cv::Rect(640,220,640,640));
        mean+=cv::norm(expected,roi,cv::NORM_L1)/double(roi.total()*3);
        maximum=std::max(maximum,cv::norm(expected,roi,cv::NORM_INF));
        baseline.write(expected);partial.write(roi);
    }
    std::cout<<"frames=100 pixel_mean_abs="<<mean/100<<" pixel_max_abs="<<maximum<<"\n";
    return 0;
}
