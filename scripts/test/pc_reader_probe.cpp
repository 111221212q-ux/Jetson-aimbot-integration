#include <algorithm>
#include <atomic>
#include <chrono>
#include <fstream>
#include <iostream>
#include <thread>
#include <vector>
#include "io/pc_reader.h"

int main(int argc,char** argv){
    int seconds=20,port=18804,expected_game=0,slow_ms=0,size=640,crop=640;std::string bind="192.168.55.1",peer="192.168.55.100",output="/tmp/pc-reader-probe.json";
    for(int i=1;i+1<argc;i+=2){std::string key=argv[i],value=argv[i+1];
        if(key=="--size")size=std::stoi(value);else if(key=="--crop")crop=std::stoi(value);else if(key=="--seconds")seconds=std::stoi(value);else if(key=="--port")port=std::stoi(value);
        else if(key=="--expected-game")expected_game=std::stoi(value);else if(key=="--slow-ms")slow_ms=std::stoi(value);
        else if(key=="--bind")bind=value;else if(key=="--peer")peer=value;else if(key=="--output")output=value;else return 2;}
    std::atomic<bool> running{true};std::atomic<uint64_t> epoch{0};
    PcFrameReader reader(running,epoch,40,peer,uint32_t(expected_game));
    if(!reader.open(bind,uint16_t(port),2560,1440,uint32_t(size),uint32_t(crop)))return 3;
    std::cout<<"READY\n"<<std::flush;
    auto start=std::chrono::steady_clock::now();std::vector<double> ages,decode;
    uint64_t frames=0;cv::Mat first;uint32_t first_crc=0;
    while(std::chrono::duration<double>(std::chrono::steady_clock::now()-start).count()<seconds){
        cv::Mat image;PcFrameMeta meta;
        if(!reader.read(image,meta))continue;
        if(pc_crc32(image.data,size_t(size)*size*3)!=meta.crc)return 4;
        if(first.empty()){first=image;first_crc=meta.crc;
            std::ofstream raw(output+".first.bgr",std::ios::binary);raw.write(reinterpret_cast<char*>(image.data),size_t(size)*size*3);}
        ++frames;ages.push_back(double(pc_steady_us()-meta.capture_us)/1000);decode.push_back(meta.decode_ms);
        if(slow_ms)std::this_thread::sleep_for(std::chrono::milliseconds(slow_ms));
    }
    running=false;reader.close();
    if(!first.empty()&&pc_crc32(first.data,size_t(size)*size*3)!=first_crc)return 5;
    std::sort(ages.begin(),ages.end());std::sort(decode.begin(),decode.end());
    std::ofstream json(output);
    json<<"{\"frames\":"<<frames<<",\"received\":"<<reader.received()<<",\"published\":"<<reader.published()
        <<",\"dropped\":"<<reader.dropped()<<",\"expired\":"<<reader.expired()<<",\"errors\":"<<reader.errors()
        <<",\"crc_errors\":"<<reader.crc_errors()<<",\"bytes\":"<<reader.bytes()<<",\"epoch\":"<<epoch.load();
    if(!ages.empty())json<<",\"age_ms_p50\":"<<ages[ages.size()/2]<<",\"age_ms_p95\":"<<ages[size_t(.95*(ages.size()-1))]
        <<",\"decode_ms_p50\":"<<decode[decode.size()/2]<<",\"immutable_storage\":true";
    json<<"}\n";json.close();std::ifstream result(output);std::cout<<result.rdbuf();return 0;
}
