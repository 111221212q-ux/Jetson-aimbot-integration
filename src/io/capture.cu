// ============================================================================
//  capture.cu — ai_thread 的实现: 引擎反序列化与张量绑定, GStreamer 管道搭建
//    (整幅预览 / 居中裁剪两种管道), 逐帧采集 → 预处理 → 推理 → 输出解析 →
//    NMS → FOV 目标筛选 → estimator_step; 标定采样 (640 居中裁切 → 320 相关域 →
//    3×3 块一维投影相位相关 → 静止簇剔除取中位, 见 core/calib.h) 与
//    g_calib_request 驱动的拟合/回写, 三源截图入队与预览叠加。
//    标定期间**整条推理链跳过** (标定既不需要检测也不需要注入, 省下的 GPU/CPU 付
//    相关的账; 发布的目标自然过期, 跑完首次检测经既有 TRACK_JUMP_GATE 重锁)。
// ============================================================================

#include "io/capture.h"
#include "io/direction_alert.h"
#include "core/auto_flash.h"

#include <algorithm>
#include <cerrno>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <deque>
#include <fstream>
#include <iostream>
#include <iomanip>
#include <memory>
#include <random>
#include <sstream>
#include <sys/wait.h>
#include <thread>
#include <unistd.h>
#include <vector>

#include <cuda_fp16.h>

#include "core/calib.h"
#include "core/estimator.h"
#include "core/state.h"
#include "core/trt.h"
#include "core/target_lock.h"
#include "core/jpeg_roi.h"
#include "io/jpeg_reader.h"
#include "io/obs_reader.h"
#include "io/pc_reader.h"
#include "io/reticle.h"
#include "io/trt_graph.h"
#include "io/pad_output.h"
#include "io/calib_run.h"

// conf / y_off / fov 每帧从热参数原子取快照 (帧内一致), 未收热参时值与 CLI 一致
void ai_thread(std::string model_path, int target_cls,
               std::string cam_dev, int cam_fps, bool preview,
               float init_l, std::string persist_path, const char* cal_var,
               CalMode cal_mode,
               std::string out_dir, int fire_ms, double auto_s,
               int cooldown_ms, int jpeg_quality, CaptureOptions options) {
    const int cam_w=options.source_width, cam_h=options.source_height;
    const bool pc_input=options.source=="pc";
    const bool obs_input=options.source=="obs";
    const bool apex_pc=pc_input&&options.pc_game_code==3;
    const bool apex_calibrated_geometry=apex_pc&&cam_w==416&&cam_h==416&&options.pc_crop_size==932&&
        options.pc_desktop_width==2560&&options.pc_desktop_height==1440;
    // Horizontal HID-to-capture estimate from the APEX ADS calibration and source-age log.
    constexpr int64_t apex_ads_capture_response_us=14000;
    const float coordinate_scale=pc_input?options.pc_coordinate_scale:1;
    const float source_per_wire=pc_input?float(options.pc_crop_size)/cam_w:1;
    const float control_pixel_scale=coordinate_scale/source_per_wire;
    const float nms_iou_thr=0.45f;
    const bool collecting_enabled = !out_dir.empty();

    std::ifstream ef(model_path, std::ios::binary);
    auto fail=[](const char* msg) { std::cerr<<msg<<"\n"; capture_failed=true; global_running=false; };
    std::ofstream telemetry;
    if (!options.telemetry.empty()) {
        telemetry.open(options.telemetry+".detections.jsonl");
        if (!telemetry) {fail("Cannot open detection telemetry");return;}
    }
    if (!ef.good()) { fail("AI: 无法打开模型"); return; }
    ef.seekg(0,std::ios::end); size_t esz=ef.tellg(); ef.seekg(0,std::ios::beg);
    std::vector<char> edata(esz); ef.read(edata.data(),esz); ef.close();

    std::unique_ptr<nvinfer1::IRuntime,TRTDestroy> rt(nvinfer1::createInferRuntime(gLogger));
    if (!rt) { fail("TensorRT runtime creation failed"); return; }
    std::unique_ptr<nvinfer1::ICudaEngine,TRTDestroy> eng(rt->deserializeCudaEngine(edata.data(),esz));
    if (!eng) { fail("Engine deserialization failed; rebuild on this Nano"); return; }
    std::unique_ptr<nvinfer1::IExecutionContext,TRTDestroy> ctx(eng->createExecutionContext());
    if (!ctx) { fail("Engine context creation failed"); return; }
    ReticleModel reticle_model;
    bool reticle_enabled=false;
    if(!options.reticle_engine.empty()){
        reticle_enabled=reticle_model.open(*rt,options.reticle_engine,options.reticle_threshold,pc_input);
        if(reticle_enabled)std::cout<<"[RETICLE] 128x128 center crop, confidence "<<options.reticle_threshold<<std::endl;
        else std::cerr<<"[RETICLE] Model unavailable; using the frame center\n";
    }

    int nio=eng->getNbIOTensors(); std::string in_name,out_name;
    for (int i=0;i<nio;++i) { const char* nm=eng->getIOTensorName(i);
        auto m=eng->getTensorIOMode(nm);
        if (m==nvinfer1::TensorIOMode::kINPUT&&in_name.empty()) in_name=nm;
        if (m==nvinfer1::TensorIOMode::kOUTPUT&&out_name.empty()) out_name=nm; }

    if (nio!=2||in_name.empty()||out_name.empty()) { fail("One input and one output tensor required"); return; }
    auto in_dims=eng->getTensorShape(in_name.c_str());
    auto in_dt=eng->getTensorDataType(in_name.c_str());
    auto out_dt=eng->getTensorDataType(out_name.c_str());
    if ((in_dt!=nvinfer1::DataType::kFLOAT&&in_dt!=nvinfer1::DataType::kHALF)||
        (out_dt!=nvinfer1::DataType::kFLOAT&&out_dt!=nvinfer1::DataType::kHALF)) {
        fail("Only FP32/FP16 I/O tensors are supported"); return;
    }
    if (hasDynamicDim(in_dims)) {
        auto opt=eng->getProfileShape(in_name.c_str(),0,nvinfer1::OptProfileSelector::kOPT);
        ctx->setInputShape(in_name.c_str(),opt); }
    auto real_in=ctx->getTensorShape(in_name.c_str());
    if (real_in.nbDims!=4||real_in.d[0]!=1||real_in.d[1]!=3||hasDynamicDim(real_in)) {
        fail("Expected input [1,3,H,W]"); return;
    }
    int iw=real_in.d[3], ih=real_in.d[2];
    const bool letterbox=(options.preprocess=="letterbox");
    if(pc_input&&(!::pc_input::geometry(uint32_t(iw),uint32_t(options.pc_crop_size))||
       ih!=iw||cam_w!=iw||cam_h!=ih||letterbox||!options.video.empty())){
        fail("PC capture geometry must match the square model input");return;
    }
    int cap_w=(pc_input||obs_input)?iw:letterbox?cam_w:std::max(CAP_SIZE,iw), cap_h=(pc_input||obs_input)?ih:letterbox?cam_h:std::max(CAP_SIZE,ih);
    if (iw<=0||ih<=0||(!obs_input&&(cap_w>cam_w||cap_h>cam_h))) { fail("Unsupported model input geometry"); return; }
    float cx0=cap_w/2.0f, cy0=cap_h/2.0f;

    auto out_dims=ctx->getTensorShape(out_name.c_str());
    if (volume(out_dims)==0) out_dims=eng->getTensorShape(out_name.c_str());
    OutputLayout ol;
    if (hasDynamicDim(out_dims)||!parseOutputLayout(out_dims,ol)||ol.attrs<5) {
        fail("Unsupported output tensor layout"); return;
    }
    long G=(long)(iw/8)*(ih/8)+(long)(iw/16)*(ih/16)+(long)(iw/32)*(ih/32);
    bool end_shape=(out_dims.nbDims==3&&out_dims.d[0]==1&&out_dims.d[1]==300&&out_dims.d[2]==6);
    bool end2end=options.output_format=="end2end"||(options.output_format=="auto"&&end_shape);
    if(end2end&&(!end_shape||options.expected_classes<=0)){
        fail("End-to-end requires [1,300,6] and an explicit class count");return;
    }
    bool yolov5=(!end2end&&ol.num==3*G);
    int nclass=end2end?options.expected_classes:ol.attrs-(yolov5?5:4);
    if (options.expected_classes>0 && nclass!=options.expected_classes) {
        fail("Engine class count differs from profile"); return;
    }
    if (options.classes.empty()) options.classes.push_back(target_cls);
    for (int c:options.classes) if (c<0||c>=nclass) { fail("Target class is outside model labels"); return; }
    const bool head_gap_support=options.support_head_class>=0||options.support_body_class>=0;
    if(head_gap_support&&(!pc_input||options.support_head_class<0||options.support_body_class<0||
       options.support_head_class>=nclass||options.support_body_class>=nclass||
       options.support_head_class==options.support_body_class)){
        fail("Head gap support needs distinct PC model classes");return;
    }
    const float nominal_period_ms=1000.0f/std::max(1,cam_fps);
    for (int c:options.direction_classes) if(c<0||c>=nclass){fail("Direction class is outside model labels");return;}
    DirectionAlert direction(options.direction_game);
    for(int c:options.ads_classes)if(c<0||c>=nclass||std::find(options.classes.begin(),options.classes.end(),c)==options.classes.end()){
        fail("ADS-only classes must belong to the target set");return;
    }
    for(int c:options.spray_body_classes)if(c<0||c>=nclass){fail("Spray body class is outside model labels");return;}
    for(int c:options.spray_head_classes)if(c<0||c>=nclass){fail("Spray head class is outside model labels");return;}
    if(!options.tracking_lead.classes_fit(nclass)){
        fail("Tracking lead classes are outside model labels");return;
    }
    if(!options.cs2_factions.fits(nclass)){
        fail("CS2 faction classes are outside model labels");return;
    }
    bool frame_ads=false;
    uint64_t cs2_faction=g_cs2_faction.load();
    bool ballistic_body_needed=false;
    auto ads_only=[&](int c){return std::find(options.ads_classes.begin(),options.ads_classes.end(),c)!=options.ads_classes.end();};
    auto allowed=[&](int c) {
        return (!options.cs2_factions.enabled()||options.cs2_factions.accepts(c,cs2_faction&1))&&
               targetClassAllowed(c,options.classes,options.ads_classes,frame_ads);
    };
    auto enemy_class=[&](int id){
        const auto& classes=options.auto_fire_classes;
        return std::find(classes.begin(),classes.end(),id)!=classes.end();
    };
    auto detect_class=[&](int id){return allowed(id)||(options.auto_flash_height&&enemy_class(id))||
        (ballistic_body_needed&&id==options.ballistic_body_class);};
    auto direction_class=[&](int id){
        const auto& classes=options.direction_classes;
        return (!options.cs2_factions.enabled()||options.cs2_factions.accepts(id,cs2_faction&1))&&
               std::find(classes.begin(),classes.end(),id)!=classes.end();
    };
    auto priority=[&](int c) { return int(std::find(options.classes.begin(),options.classes.end(),c)-options.classes.begin()); };
    auto offset=[&](int c,float fallback) { int p=priority(c); return p<int(options.offsets.size())?options.offsets[p]:fallback; };
    auto pixel_shift=[&](int c) { int p=priority(c); return p<int(options.offset_pixels.size())?options.offset_pixels[p]:0.0f; };
    auto min_height=[&](int c) { int p=priority(c); return p<int(options.offset_min_heights.size())?options.offset_min_heights[p]:0.0f; };
    auto meets_tracking_height=[&](const Detection& detection) {
        if (options.target_min_heights.empty()) return true;
        const int index=priority(detection.class_id);
        return index>=int(options.target_min_heights.size())||
               detection.h*source_per_wire>=options.target_min_heights[index];
    };
    std::cout<<"模型: "<<(end2end?"端到端":yolov5?"YOLOv5":"YOLOv8/11")
             <<" "<<iw<<"x"<<ih;
    std::cout<<" "<<nclass<<"类";
    std::cout<<"\n";

    size_t ivol=volume(real_in),ovol=volume(out_dims);
    size_t ibytes=ivol*elemSize(in_dt),obytes=ovol*elemSize(out_dt);
    size_t bgr_bytes=(size_t)cap_w*cap_h*3;
    size_t nv12_bytes=(size_t)cap_w*cap_h*3/2;
    void *d_in=nullptr,*d_out=nullptr,*d_bgr=nullptr,*d_model_bgr=nullptr,*d_reticle_bgr=nullptr,*h_out=nullptr,*h_bgr=nullptr;
    CHECK_CUDA(cudaMalloc(&d_in,ibytes)); CHECK_CUDA(cudaMalloc(&d_out,obytes));
    if (reticle_enabled) CHECK_CUDA(cudaMalloc(&d_reticle_bgr,bgr_bytes));
    // Unified zero-copy host/device input buffer avoids pageable H2D staging on Jetson.
    bool mapped_bgr=(cudaHostAlloc(&h_bgr,bgr_bytes,cudaHostAllocMapped)==cudaSuccess &&
                     cudaHostGetDevicePointer(&d_bgr,h_bgr,0)==cudaSuccess);
    if (!mapped_bgr) {
        if (h_bgr) { cudaFreeHost(h_bgr); h_bgr=nullptr; }
        CHECK_CUDA(cudaMalloc(&d_bgr,bgr_bytes));
    }
    bool need_crop=(iw!=cap_w||ih!=cap_h);
    if (need_crop) CHECK_CUDA(cudaMalloc(&d_model_bgr,(size_t)iw*ih*3));
    else d_model_bgr=d_bgr;
    int m_off_x=(cap_w-iw)/2, m_off_y=(cap_h-ih)/2;
    CHECK_CUDA(cudaHostAlloc(&h_out,obytes,cudaHostAllocDefault));
    std::vector<float> ofbuf; if (out_dt==nvinfer1::DataType::kHALF) ofbuf.resize(ovol);
    cudaStream_t stream; CHECK_CUDA(cudaStreamCreate(&stream));
    ctx->setTensorAddress(in_name.c_str(),d_in);
    ctx->setTensorAddress(out_name.c_str(),d_out);
    TrtGraph inference_graph,reticle_graph;
    bool graph_is_nv12=false,reticle_graph_is_nv12=false;

    int crop_x=(cam_w-cap_w)/2, crop_y=(cam_h-cap_h)/2;
    const std::string fps_caps=(cam_fps>1)
        ? (",framerate=(fraction)["+std::to_string(cam_fps-1)+"/1,"+std::to_string(cam_fps+1)+"/1]")
        : (",framerate="+std::to_string(cam_fps)+"/1");
    std::string base="v4l2src device="+cam_dev+" ! video/x-raw,format=NV12,width="
        +std::to_string(cam_w)+",height="+std::to_string(cam_h)+fps_caps+" ! ";
    std::string full_pipe=base+"nvvidconv ! video/x-raw,format=BGRx ! videoconvert "
        "! video/x-raw,format=BGR ! appsink drop=true max-buffers=1 sync=false";
    std::string crop_lowlat_pipe=base+"queue max-size-buffers=1 leaky=downstream ! nvvidconv output-buffers=1 left="+std::to_string(crop_x)
        +" right="+std::to_string(crop_x+cap_w)+" top="+std::to_string(crop_y)
        +" bottom="+std::to_string(crop_y+cap_h)+" ! video/x-raw,width="+std::to_string(cap_w)
        +",height="+std::to_string(cap_h)+",format=NV12 ! appsink drop=true max-buffers=1 sync=false";
    std::string crop_pipe=base+"queue max-size-buffers=1 leaky=downstream ! nvvidconv output-buffers=2 left="+std::to_string(crop_x)
        +" right="+std::to_string(crop_x+cap_w)+" top="+std::to_string(crop_y)
        +" bottom="+std::to_string(crop_y+cap_h)+" ! video/x-raw,width="+std::to_string(cap_w)
        +",height="+std::to_string(cap_h)+",format=NV12 ! appsink drop=true max-buffers=1 sync=false";
    std::string crop_bgr_pipe=base+"nvvidconv output-buffers=2 left="+std::to_string(crop_x)
        +" right="+std::to_string(crop_x+cap_w)+" top="+std::to_string(crop_y)
        +" bottom="+std::to_string(crop_y+cap_h)+" ! video/x-raw,width="+std::to_string(cap_w)
        +",height="+std::to_string(cap_h)+",format=BGRx ! videoconvert "
        "! video/x-raw,format=BGR ! appsink drop=true max-buffers=1 sync=false";

    cv::VideoCapture cap;
    JpegRoiReader jpeg_source(global_running,TARGET_STALE_MS);
    ObsUdpReader obs_source(global_running,TARGET_STALE_MS);
    PcFrameReader pc_source(global_running,g_pc_source_epoch,options.pc_max_age_ms,
                            "192.168.55.100",uint32_t(options.pc_game_code));
    bool jpeg_roi=!pc_input&&!obs_input&&options.mjpeg_roi&&options.format=="MJPG"&&!letterbox&&!preview&&
                  !collecting_enabled&&options.video.empty();
    bool full_frames=!obs_input&&(letterbox||preview||options.format!="NV12"||!options.video.empty());
    std::string mjpeg_full_pipe;
    if(pc_input){
        full_frames=false;
        if(!pc_source.open(options.pc_bind,uint16_t(options.pc_port),
                           uint32_t(options.pc_desktop_width),uint32_t(options.pc_desktop_height),
                           uint32_t(cam_w),uint32_t(options.pc_crop_size))){
            fail("Cannot bind private PC input socket");return;
        }
        std::cout<<"[PC INPUT] "<<options.pc_crop_size<<" to "<<cam_w<<" BGR; clock-synced latest frame only\n";
    }
    else if(obs_input){
        full_frames=false;
        if(!obs_source.open(options.obs_bind,options.obs_port,iw,ih,options.obs_codec)){
            fail("Cannot start OBS UDP receiver");return;
        }
        std::cout<<"[OBS INPUT] listening udp://"<<options.obs_bind<<":"<<options.obs_port
                 <<" ("<<options.obs_codec<<", "<<iw<<"x"<<ih<<" NVDEC NV12)\n";
    }
    else if (!options.video.empty()) cap.open(options.video,cv::CAP_FFMPEG);
    else if (options.format=="MJPG"||options.format=="YUY2") {
        std::string pipe="v4l2src device="+cam_dev+" ! ";
        pipe+=options.format=="MJPG"?"image/jpeg":"video/x-raw,format=YUY2";
        pipe+=",width="+std::to_string(cam_w)+",height="+std::to_string(cam_h)+fps_caps+" ! ";
        if (options.format=="MJPG") pipe+="jpegdec ! ";
        pipe+="videoconvert ! video/x-raw,format=BGR ! appsink drop=true max-buffers=1 sync=false";
        mjpeg_full_pipe=pipe;
        if(jpeg_roi){
            std::string compressed="v4l2src device="+cam_dev+" ! image/jpeg,width="+
                std::to_string(cam_w)+",height="+std::to_string(cam_h)+fps_caps+
                " ! appsink drop=true max-buffers=1 sync=false";
            if(jpeg_source.open(compressed,cam_w,cam_h,cv::Rect(crop_x,crop_y,cap_w,cap_h))){
                full_frames=false;std::cout<<"[JPEG] asynchronous native-pixel ROI decode; latest frame only\n";}
            else{jpeg_roi=false;cap.open(pipe,cv::CAP_GSTREAMER);}
        }else if(options.format=="MJPG"&&!letterbox&&!preview&&!collecting_enabled&&options.video.empty()){
            std::string hw_nv12_lowlat_pipe="v4l2src device="+cam_dev+" ! image/jpeg,width="+
                std::to_string(cam_w)+",height="+std::to_string(cam_h)+fps_caps+
                " ! queue max-size-buffers=1 leaky=downstream ! jpegparse ! nvv4l2decoder mjpeg=1 disable-dpb=true enable-full-frame=true enable-max-performance=1 num-extra-surfaces=0 ! nvvidconv output-buffers=1 left="+
                std::to_string(crop_x)+" right="+std::to_string(crop_x+cap_w)+" top="+
                std::to_string(crop_y)+" bottom="+std::to_string(crop_y+cap_h)+
                " ! video/x-raw,width="+std::to_string(cap_w)+",height="+std::to_string(cap_h)+
                ",format=NV12 ! appsink drop=true max-buffers=1 sync=false";
            std::string hw_nv12_pipe="v4l2src device="+cam_dev+" ! image/jpeg,width="+
                std::to_string(cam_w)+",height="+std::to_string(cam_h)+fps_caps+
                " ! queue max-size-buffers=1 leaky=downstream ! jpegparse ! nvv4l2decoder mjpeg=1 disable-dpb=true enable-full-frame=true enable-max-performance=1 num-extra-surfaces=0 ! nvvidconv output-buffers=2 left="+
                std::to_string(crop_x)+" right="+std::to_string(crop_x+cap_w)+" top="+
                std::to_string(crop_y)+" bottom="+std::to_string(crop_y+cap_h)+
                " ! video/x-raw,width="+std::to_string(cap_w)+",height="+std::to_string(cap_h)+
                ",format=NV12 ! appsink drop=true max-buffers=1 sync=false";
            std::string hw_bgr_pipe="v4l2src device="+cam_dev+" ! image/jpeg,width="+
                std::to_string(cam_w)+",height="+std::to_string(cam_h)+fps_caps+
                " ! jpegparse ! nvv4l2decoder mjpeg=1 disable-dpb=true enable-full-frame=true enable-max-performance=1 num-extra-surfaces=0 ! nvvidconv output-buffers=2 left="+
                std::to_string(crop_x)+" right="+std::to_string(crop_x+cap_w)+" top="+
                std::to_string(crop_y)+" bottom="+std::to_string(crop_y+cap_h)+
                " ! video/x-raw,width="+std::to_string(cap_w)+",height="+std::to_string(cap_h)+
                ",format=BGRx ! videoconvert ! video/x-raw,format=BGR ! appsink drop=true max-buffers=1 sync=false";
            if(cap.open(hw_nv12_lowlat_pipe,cv::CAP_GSTREAMER)){
                full_frames=false;std::cout<<"[JPEG] low-latency hardware NVDEC + nvvidconv zero-copy NV12 ROI crop\n";
            }else if(cap.open(hw_nv12_pipe,cv::CAP_GSTREAMER)){
                full_frames=false;std::cout<<"[JPEG] hardware NVDEC + nvvidconv zero-copy NV12 ROI crop\n";
            }else if(cap.open(hw_bgr_pipe,cv::CAP_GSTREAMER)){
                full_frames=false;std::cout<<"[JPEG] hardware NVDEC + nvvidconv BGR ROI crop\n";
            }else{cap.open(pipe,cv::CAP_GSTREAMER);}
        }else cap.open(pipe,cv::CAP_GSTREAMER);
    } else if(!full_frames){
        if(!cap.open(crop_lowlat_pipe,cv::CAP_GSTREAMER)&&!cap.open(crop_pipe,cv::CAP_GSTREAMER))cap.open(crop_bgr_pipe,cv::CAP_GSTREAMER);
    } else cap.open(full_pipe, cv::CAP_GSTREAMER);
    if (!pc_input&&!obs_input&&!jpeg_roi&&!cap.isOpened()) { fail("Cannot open capture source"); return; }
    if (preview) cv::namedWindow("Aimbot",cv::WINDOW_AUTOSIZE);
    const std::string source_name=pc_input?"PC "+std::to_string(options.pc_crop_size)+"→"+std::to_string(cam_w):
        obs_input?"OBS udp://"+options.obs_bind+":"+std::to_string(options.obs_port):cam_dev;
    std::cout<<"✅ AI 线程已启动 ("<<cam_fps<<" fps, "<<source_name<<")\n";

    EstimatorState est;
    TargetLock target_lock;
    bool previous_ads=ads_down();
    bool previous_hip_continuous=false;
    bool previous_spray_body=false;
    bool previous_spray_has_body=false;
    LedgerPxScale previous_scale=own_motion_scale();

    // 标定采样状态: l_est 是运行态里唯一的标定量 (回写只有延迟), 拟合在
    //   g_calib_request 时一次跑完 (计划/窗口/拟合/诊断/回写都在 io/calib_run.h)
    float l_est=init_l;
    std::deque<CalibSample> hist; bool was_collecting=false;
    CalibSampler sampler;
    cv::Mat prev_dom;                      // 上一帧的相关域图 (CV_32F 320×320)
    long collect_frames=0, collect_samples=0;
    double collect_ms=0.0;                 // 采样本身的累计耗时 (每帧成本实测)
    auto cal_t0=std::chrono::steady_clock::now();
    const size_t hist_max=(size_t)std::max(60, cal_hist_frames(cal_mode,cam_fps));

    std::mt19937 rng(std::random_device{}());
    std::uniform_real_distribution<double> jitter(0.5,1.5);
    auto roll_auto=[&](){ return std::chrono::milliseconds((long)(auto_s*1000.0*(jitter(rng)))); };
    auto t_start=std::chrono::steady_clock::now();
    auto next_auto=t_start+roll_auto();
    auto last_save=t_start-std::chrono::hours(1);
    auto last_fire=t_start-std::chrono::hours(1);
    long n_fire=0, n_det=0, n_auto=0;

    cv::Mat frame, cap_img;
    int read_fails=0;
    long fps_cnt=0; auto fps_t0=std::chrono::steady_clock::now();
    long total_frames=0,detected_frames=0,target_frames=0;
    const double lb_scale=std::min(double(iw)/cap_w,double(ih)/cap_h);
    const int lb_w=int(std::round(cap_w*lb_scale)),lb_h=int(std::round(cap_h*lb_scale));
    const int lb_x=(iw-lb_w)/2,lb_y=(ih-lb_h)/2;
    cv::Mat model_image;
    uint64_t previous_source_epoch=0;
    uint64_t previous_obs_epoch=0;
    uint64_t previous_ballistic_selection=0;
    int64_t previous_capture_us=0;
    auto invalidate_source=[&]{
        std::lock_guard<std::mutex> lock(g_target.mtx);
        g_target.valid=false;g_target.fire=FireDetection{};
    };
    auto pipeline_at=std::chrono::steady_clock::now();
    uint64_t reported_input=0,reported_inferences=0,completed_inferences=0;
    uint64_t supported_head_gaps=0;
    uint64_t blank_frames_window=0,blank_streak=0;
    bool blank_reported=false;
    int blank_luma_sample=0;
    auto blank_started_at=std::chrono::steady_clock::now();
    std::vector<double> processing_samples,source_age_samples;
    std::deque<double> normal_proc_ring;
    auto write_calib_profile=[&](const CalResult& cr,double proc_p50,int spd_x,int spd_y)->bool{
        if(options.calib_profile.empty())return false;
        const size_t slash=options.calib_profile.rfind('/');
        if(slash==std::string::npos)return false;
        const std::string prof_dir=options.calib_profile.substr(0,slash);
        const size_t pslash=prof_dir.rfind('/');
        if(pslash==std::string::npos)return false;
        const std::string helper=prof_dir.substr(0,pslash)+"/scripts/calib_writeback.py";
        auto fmt=[](double v,int prec){
            char buf[32];snprintf(buf,sizeof(buf),"%.*f",prec,v);return std::string(buf);
        };
        std::vector<std::string> args={
            "/usr/bin/python3",helper,
            "--profile",options.calib_profile,
            "--channel-ms",fmt(cr.l_est,2),
            "--proc-ms",fmt(proc_p50,4),
            "--mad-ms",fmt(cr.used_edges?cr.l_stop_mad:cr.l_tail_mad,2),
            "--readings",std::to_string(cr.used_edges?cr.l_stop_n:cr.l_tail_n),
            "--stop-ms",fmt(cr.l_stop,2),
            "--onset-ms",fmt(cr.l_onset,2),
            "--sample-interval-ms",fmt(cr.dt_ms,3)
        };
        if(cr.l_axis_n[0]>0&&cr.l_axis_n[1]>0){
            args.push_back("--x-ms");args.push_back(fmt(cr.l_axis[0],2));
            args.push_back("--y-ms");args.push_back(fmt(cr.l_axis[1],2));
        }
        if(spd_x>0||spd_y>0){
            args.push_back("--speed-mode");args.push_back(cr.ads?"ads":"hip");
            if(spd_x>0){args.push_back("--speed-x");args.push_back(std::to_string(spd_x));}
            if(spd_y>0){args.push_back("--speed-y");args.push_back(std::to_string(spd_y));}
            if(cr.px_per_count_n[0]>0){args.push_back("--px-per-count-x");args.push_back(fmt(cr.px_per_count[0],4));}
            if(cr.px_per_count_n[1]>0){args.push_back("--px-per-count-y");args.push_back(fmt(cr.px_per_count[1],4));}
        }
        std::vector<char*> cargv;cargv.reserve(args.size()+1);
        for(auto& s:args)cargv.push_back(s.data());
        cargv.push_back(nullptr);
        pid_t pid=fork();
        if(pid<0)return false;
        if(pid==0){execv(cargv[0],cargv.data());_exit(127);}
        int status=0;
        while(waitpid(pid,&status,0)<0){if(errno!=EINTR)return false;}
        return WIFEXITED(status)&&WEXITSTATUS(status)==0;
    };
    auto report_pipeline=[&]{
        auto stamp=std::chrono::steady_clock::now();
        double seconds=std::chrono::duration<double>(stamp-pipeline_at).count();
        // Match the console's existing two-second resource sampling interval.
        if(seconds<2)return;
        uint64_t input_count=pc_input?pc_source.received():obs_input?obs_source.received():uint64_t(total_frames);
        auto quantile=[](std::vector<double> values,double q){
            if(values.empty())return 0.0;std::sort(values.begin(),values.end());
            return values[size_t(q*(values.size()-1))];
        };
        std::ostringstream out;
        out<<"[PIPELINE] {\"pid\":"<<getpid()<<",\"source\":"<<std::quoted(options.source)
           <<",\"connected\":"<<((pc_input?pc_source.connected():obs_input?obs_source.connected():cap.isOpened())?"true":"false")
           <<",\"input_fps\":"<<(input_count-reported_input)/seconds
           <<",\"inference_fps\":"<<(completed_inferences-reported_inferences)/seconds
           <<",\"processing_ms_p50\":"<<quantile(processing_samples,.5)
           <<",\"processing_ms_p95\":"<<quantile(processing_samples,.95)
           <<",\"source_age_ms_p50\":"<<quantile(source_age_samples,.5)
           <<",\"source_age_ms_p95\":"<<quantile(source_age_samples,.95)
           <<",\"received\":"<<(obs_input?obs_source.received():pc_source.received())
           <<",\"latest_drops\":"<<(obs_input?obs_source.dropped():pc_source.dropped())
           <<",\"expired\":"<<pc_source.expired()<<",\"crc_errors\":"<<pc_source.crc_errors()
           <<",\"input_size\":"<<iw<<",\"native_roi_size\":"<<(pc_input?options.pc_crop_size:(obs_input&&options.obs_crop_size>0?options.obs_crop_size:cap_w))
           <<",\"source_epoch\":"<<(pc_input?g_pc_source_epoch.load():obs_input?previous_obs_epoch:0)
           <<",\"max_frame_age_ms\":"<<(pc_input?options.pc_max_age_ms:0)
           <<",\"cuda_graph\":"<<(inference_graph.active()?"true":"false");
        if(head_gap_support)out<<",\"supported_head_gaps\":"<<supported_head_gaps;
        if(blank_frames_window>0)out<<",\"blank_frames\":"<<blank_frames_window;
        if(options.tracking_lead.configured()){
            out<<",\"tracking_lead_enabled\":"<<(options.tracking_lead.enabled()?"true":"false");
            std::lock_guard<std::mutex> lock(g_target.mtx);
            const auto& target=g_target.fire;
            if(ads_down()&&g_target.valid&&target.tracking_height_px>0&&
               target.ballistic_selection==g_ballistic_selection.load()&&
               elapsed_ms(stamp,g_target.t_pub)<TARGET_STALE_MS&&
               source_fresh(g_target.source,g_pc_source_epoch.load(),pc_steady_us())){
                const auto scale=g_target.source.pixels_per_unit;
                out<<",\"tracking_lead\":{\"height_px\":"<<target.tracking_height_px
                   <<",\"speed_px_s\":"<<g_target.vx*scale*1000
                   <<",\"horizon_ms\":"<<target.tracking_lead_ms
                   <<",\"offset_px\":"<<target.tracking_lead*scale<<'}';
            }
        }
        out<<'}';
        std::cout<<out.str()<<"\n";
        processing_samples.clear();source_age_samples.clear();
        blank_frames_window=0;
        pipeline_at=stamp;reported_input=input_count;reported_inferences=completed_inferences;
    };

    while (global_running) {
        report_pipeline();
        frame_ads=ads_down();
        const auto active_cs2_faction=g_cs2_faction.load();
        const bool faction_changed=active_cs2_faction!=cs2_faction;
        if(faction_changed){cs2_faction=active_cs2_faction;est=EstimatorState{};target_lock=TargetLock{};}
        const auto ballistic_selection=g_ballistic_selection.load();
        const auto& ballistic=options.ballistics[ballistic_selection&3];
        ballistic_body_needed=frame_ads&&ballistic.body_px>0;
        double roi_decode_ms=0,roi_queue_ms=0;
        PcFrameMeta pc_meta;SourceStamp frame_source;bool source_reseed=false;
        uint64_t obs_epoch=0;
        bool received=pc_input?pc_source.read(frame,pc_meta):
            (obs_input?obs_source.read(frame,obs_epoch):
            (jpeg_roi?jpeg_source.read(frame,roi_decode_ms,roi_queue_ms):cap.read(frame)));
        if (!received) {
            if(pc_input||obs_input){
                // A missing sender never tears down physical mouse passthrough.
                if(obs_input&&!obs_source.connected())invalidate_source();
                continue;
            }
            if(jpeg_roi&&jpeg_source.failed()){
                std::cerr<<"[JPEG] restoring full-frame backend: "<<jpeg_source.error()<<"\n";
                jpeg_source.close();jpeg_roi=false;full_frames=true;
                cap.open(mjpeg_full_pipe,cv::CAP_GSTREAMER);
                if(!cap.isOpened()){fail("Cannot restore MJPEG backend");break;}
                continue;
            }
            if (!options.video.empty()) { if (!total_frames) fail("Video contains no frames"); global_running=false; break; }
            if (++read_fails>30) { fail("AI: capture disconnected"); break; }
            std::this_thread::sleep_for(std::chrono::milliseconds(5)); continue; }
        read_fails=0;
        if(pc_input){
            frame_source=pc_meta.source;frame_source.pixels_per_unit=coordinate_scale;
            source_reseed=frame_source.epoch!=previous_source_epoch;
            if(source_reseed){
                est=EstimatorState{};target_lock=TargetLock{};previous_capture_us=0;
                reticle_model.reset_confirmation();
            }
            previous_source_epoch=frame_source.epoch;
            frame_source.period_ms=previous_capture_us>0?
                std::clamp(float(pc_meta.capture_us-previous_capture_us)/1000,1.0f,100.0f):1000.0f/cam_fps;
        } else if(obs_input) {
            source_reseed=obs_epoch!=previous_obs_epoch;
            if(source_reseed){
                est=EstimatorState{};target_lock=TargetLock{};
                previous_obs_epoch=obs_epoch;
            }
        }
        const auto processing_start=std::chrono::steady_clock::now();
        ++total_frames;
        const bool frame_nv12=!letterbox&&!full_frames&&frame.type()==CV_8UC1&&frame.cols==cap_w&&frame.rows==(cap_h*3/2)&&
            ((m_off_x&1)==0)&&((m_off_y&1)==0)&&((iw&1)==0)&&((ih&1)==0);
        if (!frame_nv12&&(frame.cols!=(full_frames?cam_w:cap_w)||frame.rows!=(full_frames?cam_h:cap_h))) {
            fail("Capture geometry differs from configured source dimensions"); break;
        }
        if(pc_input)pc_capture_valid_until_us.store(frame_source.valid_until_us);
        const float conf_thr=g_conf_thr.load(), y_off_pct=g_y_off_pct.load(),
                    fov_r=g_fov_radius.load(), max_v=g_max_v.load();

        ++fps_cnt;
        auto fps_now=std::chrono::steady_clock::now();
        double fps_dt=std::chrono::duration<double>(fps_now-fps_t0).count();
        if (fps_dt>=60.0) { std::cout<<"[AI FPS] "<<(int)(fps_cnt/fps_dt)<<" fps (上限 "
                            <<cam_fps<<")\n"; fps_cnt=0; fps_t0=fps_now; }

        cap_img=(full_frames&&!letterbox)?frame(cv::Rect(crop_x,crop_y,cap_w,cap_h)):frame;

        if(!pc_input&&options.video.empty()&&cap_w>=16&&cap_h>=16){
            uint8_t lo=255,hi=0;
            const int ch=frame_nv12?1:cap_img.channels();
            if(ch==1||ch==3){
                for(int gy=1;gy<=4;++gy){
                    const uint8_t* row=cap_img.ptr<uint8_t>((cap_h*gy)/5);
                    for(int gx=1;gx<=4;++gx){
                        const int x=(cap_w*gx)/5;
                        const uint8_t v=ch==1?row[x]:std::max({row[x*3],row[x*3+1],row[x*3+2]});
                        if(v<lo)lo=v;
                        if(v>hi)hi=v;
                    }
                }
                const bool is_blank=(hi<=18&&lo==hi);
                if(is_blank){
                    ++blank_frames_window;
                    if(blank_streak==0){blank_started_at=processing_start;blank_luma_sample=hi;}
                    ++blank_streak;
                    if(!blank_reported&&blank_streak>=6){
                        blank_reported=true;
                        std::cout<<"[CAPTURE] blank/signal-lost started (frame="<<total_frames
                                 <<", luma="<<blank_luma_sample<<")\n";
                    }
                }else{
                    if(blank_reported){
                        std::cout<<"[CAPTURE] signal recovered after "<<blank_streak<<" blank frames ("
                                 <<int(std::round(elapsed_ms(processing_start,blank_started_at)))<<" ms)\n";
                    }
                    blank_streak=0;blank_reported=false;
                }
            }
        }

        // 标定期不跑预处理/推理/NMS: 标定既不需要检测也不需要注入, 省下的 GPU/CPU
        //   正好付相关的账。检测状态自然过期 (g_target 走 TARGET_STALE_MS 超时路径),
        //   标定结束后第一帧检测重新入锁 — 既有 TRACK_JUMP_GATE 路径, 不引入新分支。
        const bool cal_collecting=g_calib_collect.load();
        if (cal_collecting&&!was_collecting) {
            hist.clear(); prev_dom.release();
            collect_frames=collect_samples=0; collect_ms=0.0;
            cal_t0=std::chrono::steady_clock::now(); }
        was_collecting=cal_collecting;

        std::vector<Detection> filtered;
        ReticleSample reticle;
        const bool show_direction=direction.due(std::chrono::steady_clock::now());
        const bool observe_support=head_gap_support&&frame_ads&&!cal_collecting&&g_aim_tracking.load();
        auto include_class=[&](int id){return detect_class(id)||(show_direction&&direction_class(id))||
                                                (observe_support&&id==options.support_body_class);};
        if (!cal_collecting) {
        if (frame_nv12!=graph_is_nv12) { inference_graph.reset(); graph_is_nv12=frame_nv12; }
        if (frame_nv12!=reticle_graph_is_nv12) { reticle_graph.reset(); reticle_graph_is_nv12=frame_nv12; }
        if (frame_nv12) {
            if (mapped_bgr) {
                if (cap_img.isContinuous() && cap_img.step==(size_t)cap_w) {
                    std::memcpy(h_bgr,cap_img.data,nv12_bytes);
                } else {
                    auto* dst=static_cast<uint8_t*>(h_bgr);
                    for (int r=0;r<cap_h*3/2;++r) std::memcpy(dst+r*(size_t)cap_w,cap_img.ptr(r),(size_t)cap_w);
                }
            } else {
                CHECK_CUDA(cudaMemcpy2DAsync(d_bgr,(size_t)cap_w,cap_img.data,cap_img.step,(size_t)cap_w,cap_h*3/2,cudaMemcpyHostToDevice,stream));
            }
            if (need_crop) {
                const uint8_t* src_y=(const uint8_t*)d_bgr+(size_t)m_off_y*cap_w+m_off_x;
                const uint8_t* src_uv=(const uint8_t*)d_bgr+(size_t)cap_w*cap_h+(size_t)(m_off_y/2)*cap_w+m_off_x;
                uint8_t* dst_y=(uint8_t*)d_model_bgr;
                uint8_t* dst_uv=(uint8_t*)d_model_bgr+(size_t)iw*ih;
                CHECK_CUDA(cudaMemcpy2DAsync(dst_y,(size_t)iw,src_y,(size_t)cap_w,(size_t)iw,ih,cudaMemcpyDeviceToDevice,stream));
                CHECK_CUDA(cudaMemcpy2DAsync(dst_uv,(size_t)iw,src_uv,(size_t)cap_w,(size_t)iw,ih/2,cudaMemcpyDeviceToDevice,stream));
            }
        } else if (letterbox) {
            model_image=cv::Mat(ih,iw,CV_8UC3,cv::Scalar(114,114,114));
            cv::resize(cap_img,model_image(cv::Rect(lb_x,lb_y,lb_w,lb_h)),cv::Size(lb_w,lb_h));
            CHECK_CUDA(cudaMemcpy2DAsync(d_model_bgr,(size_t)iw*3,model_image.data,model_image.step,
                         (size_t)iw*3,ih,cudaMemcpyHostToDevice,stream));
        } else {
        if (mapped_bgr) {
            if (cap_img.isContinuous() && cap_img.step==(size_t)cap_w*3) {
                std::memcpy(h_bgr,cap_img.data,bgr_bytes);
            } else {
                auto* dst=static_cast<uint8_t*>(h_bgr);
                const size_t row_bytes=(size_t)cap_w*3;
                for (int r=0;r<cap_h;++r) std::memcpy(dst+r*row_bytes,cap_img.ptr(r),row_bytes);
            }
        } else {
            CHECK_CUDA(cudaMemcpy2DAsync(d_bgr,(size_t)cap_w*3,
                         cap_img.data,cap_img.step,
                         (size_t)cap_w*3,cap_h,cudaMemcpyHostToDevice,stream));
        }
        if (need_crop) {
            const uint8_t* src=(const uint8_t*)d_bgr+(size_t)m_off_y*cap_w*3+m_off_x*3;
            CHECK_CUDA(cudaMemcpy2DAsync(d_model_bgr,(size_t)iw*3,
                         src,(size_t)cap_w*3,
                         (size_t)iw*3,ih,cudaMemcpyDeviceToDevice,stream));
        }
        }
        auto inference_body=[&]{
            if (frame_nv12)
                launchPreprocessNv12((const uint8_t*)d_model_bgr,d_in,iw,ih,
                                     in_dt==nvinfer1::DataType::kFLOAT,stream);
            else
                launchPreprocess((const uint8_t*)d_model_bgr,d_in,iw,ih,
                                 in_dt==nvinfer1::DataType::kFLOAT,stream);
            if(!ctx->enqueueV3(stream))return false;
            return cudaMemcpyAsync(h_out,d_out,obytes,cudaMemcpyDeviceToHost,stream)==cudaSuccess;
        };
        if(!inference_graph.run(stream,options.cuda_graph,inference_body)){fail("TensorRT execution failed");break;}
        if(reticle_enabled){
            auto enqueue_reticle=[&]{
                if(frame_nv12&&d_reticle_bgr){
                    launchNv12ToBgr((const uint8_t*)d_bgr,(uint8_t*)d_reticle_bgr,cap_w,cap_h,stream);
                    return reticle_model.enqueue_device(static_cast<const uint8_t*>(d_reticle_bgr),cap_w,cap_h,stream);
                }
                return reticle_model.enqueue_device(static_cast<const uint8_t*>(d_bgr),cap_w,cap_h,stream);
            };
            const bool queued=(pc_input||frame_nv12)?reticle_graph.run(stream,options.cuda_graph,enqueue_reticle):
                                       reticle_model.enqueue(frame,stream);
            if(!queued){
                std::cerr<<"[RETICLE] Inference unavailable; using the frame center\n";
                reticle_enabled=false;
            }
        }
        CHECK_CUDA(cudaStreamSynchronize(stream));

        const float* od=nullptr;
        if (out_dt==nvinfer1::DataType::kFLOAT) od=(const float*)h_out;
        else { auto* ho=(const __half*)h_out;
               for (size_t i=0;i<ovol;++i) ofbuf[i]=__half2float(ho[i]); od=ofbuf.data(); }

        std::vector<Detection> raw;
        for (int i=0;i<ol.num;++i) {
            Detection d;
            if (end2end) {
                if(!decodeEndToEnd(od,ol,i,nclass,conf_thr,d)||!include_class(d.class_id))continue;
            } else if (yolov5) {
                float obj=outVal(od,ol,4,i),mc=0;int ci=-1;
                for(int c=0;c<nclass;++c){float s=obj*outVal(od,ol,5+c,i);if(s>mc){mc=s;ci=c;}}
                if(mc<conf_thr||!include_class(ci))continue;
                d.cx=outVal(od,ol,0,i);d.cy=outVal(od,ol,1,i);
                d.w=outVal(od,ol,2,i);d.h=outVal(od,ol,3,i);d.conf=mc;d.class_id=ci;
            } else {
                float mc=0;int ci=-1;
                for(int c=0;c<nclass;++c){float s=outVal(od,ol,4+c,i);if(s>mc){mc=s;ci=c;}}
                if(mc<conf_thr||!include_class(ci))continue;
                d.cx=outVal(od,ol,0,i);d.cy=outVal(od,ol,1,i);
                d.w=outVal(od,ol,2,i);d.h=outVal(od,ol,3,i);d.conf=mc;d.class_id=ci;
            }
            if (std::isfinite(d.cx)&&std::isfinite(d.cy)&&std::isfinite(d.w)&&std::isfinite(d.h)&&d.w>0&&d.h>0)
                raw.push_back(d);
        }
        filtered=end2end?raw:nms(raw,nms_iou_thr);
        if (letterbox) for (auto& d:filtered) {
            float x1=std::clamp((d.cx-d.w*.5f-lb_x)/float(lb_scale),0.0f,float(cap_w));
            float x2=std::clamp((d.cx+d.w*.5f-lb_x)/float(lb_scale),0.0f,float(cap_w));
            float y1=std::clamp((d.cy-d.h*.5f-lb_y)/float(lb_scale),0.0f,float(cap_h));
            float y2=std::clamp((d.cy+d.h*.5f-lb_y)/float(lb_scale),0.0f,float(cap_h));
            d.cx=(x1+x2)*.5f; d.cy=(y1+y2)*.5f; d.w=x2-x1; d.h=y2-y1;
        }
        else if (need_crop) for (auto& d:filtered) {
            d.cx+=m_off_x; d.cy+=m_off_y; }
        }   // !cal_collecting

        if(pc_input&&!source_fresh(frame_source,g_pc_source_epoch.load(),pc_steady_us())){
            invalidate_source();est=EstimatorState{};target_lock=TargetLock{};previous_capture_us=0;
            continue;
        }
        if(pc_input)previous_capture_us=pc_meta.capture_us;
        if(reticle_enabled&&!cal_collecting){
            const auto observed_at=pc_input?std::chrono::steady_clock::time_point(std::chrono::microseconds(pc_meta.capture_us)):
                                            std::chrono::steady_clock::now();
            reticle=reticle_model.measure(frame,observed_at);
        }
        std::vector<AimCandidate> supporting_bodies;
        if(observe_support){
            for(const auto& d:filtered){
                if(d.class_id==options.support_body_class&&d.w>0&&d.h>0&&meets_tracking_height(d))
                    supporting_bodies.push_back({(d.cx-cx0)/control_pixel_scale,(d.cy-cy0)/control_pixel_scale,
                                                 d.w/control_pixel_scale,d.h/control_pixel_scale});
            }
        }
        if(show_direction){
            uint16_t sectors=0;
            const float left=letterbox?0:m_off_x, top=letterbox?0:m_off_y;
            for(const auto& d:filtered){
                if(direction_class(d.class_id))
                    sectors|=direction_segment(d.cx,d.cy,d.w,d.h,left,top,left+(letterbox?cap_w:iw),top+(letterbox?cap_h:ih));
            }
            direction.publish(sectors);
        }
        if(show_direction||observe_support)
            filtered.erase(std::remove_if(filtered.begin(),filtered.end(),
                [&](const Detection& d){return !detect_class(d.class_id);}),filtered.end());
        if(options.auto_flash_height&&!cal_collecting){
            float max_height=0;
            const float top=letterbox?0:m_off_y, bottom=letterbox?cap_h:m_off_y+ih;
            const float left=letterbox?0:m_off_x, right=letterbox?cap_w:m_off_x+iw;
            for(const auto& d:filtered){
                if(!enemy_class(d.class_id)||d.cx+d.w*.5f<=left||d.cx-d.w*.5f>=right)continue;
                const float height=std::min(d.cy+d.h*.5f,bottom)-std::max(d.cy-d.h*.5f,top);
                max_height=std::max(max_height,height*source_per_wire);
            }
            {
                std::lock_guard<std::mutex> lock(g_flash_observation_mutex);
                g_flash_observation={uint64_t(total_frames),frame_source,pc_steady_us(),max_height};
            }
            if(!ballistic_body_needed)
                filtered.erase(std::remove_if(filtered.begin(),filtered.end(),
                                              [&](const Detection& d){return !allowed(d.class_id);}),filtered.end());
        }

        float best_dx=0,best_dy=0; bool found=false;
        int best_class=-1;
        float best_conf=0;
        std::vector<AimCandidate> candidates;
        std::vector<const Detection*> ballistic_boxes;
        const bool hip_continuous=g_hip_continuous.load();
        const bool spray_body=options.spray_body_enabled&&g_spray_body_active.load(std::memory_order_relaxed);
        auto is_spray_body=[&](int id){
            return std::find(options.spray_body_classes.begin(),options.spray_body_classes.end(),id)!=options.spray_body_classes.end();
        };
        auto is_spray_head=[&](int id){
            return std::find(options.spray_head_classes.begin(),options.spray_head_classes.end(),id)!=options.spray_head_classes.end();
        };
        bool spray_has_body=false;
        if(!cal_collecting&&spray_body&&!options.spray_head_classes.empty()){
            for(const auto& d:filtered){
                if(d.w<=0||d.h<=0||!allowed(d.class_id)||(!ads_down()&&ads_only(d.class_id))||!meets_tracking_height(d))continue;
                if(hip_continuous&&!enemy_class(d.class_id))continue;
                if(is_spray_body(d.class_id)){spray_has_body=true;break;}
            }
        }
        if (!cal_collecting)
        for (auto& d:filtered) {
            if (d.w<=0||d.h<=0||!allowed(d.class_id)||(!ads_down()&&ads_only(d.class_id))||!meets_tracking_height(d)) continue;
            if (hip_continuous&&!enemy_class(d.class_id)) continue;
            if (spray_has_body&&is_spray_head(d.class_id)) continue;
            const bool override_spray=spray_body&&is_spray_body(d.class_id);
            float ty=override_spray?aim_point_y(d,options.spray_body_y_percent,0.0f,0.0f):
                aim_point_y(d,offset(d.class_id,y_off_pct),pixel_shift(d.class_id)/source_per_wire,min_height(d.class_id)/source_per_wire);
            // Keep calibrated controller/threshold units while the model sees
            // every native pixel. FOV alone is explicitly a native-pixel radius.
            candidates.push_back({(d.cx-cx0)/control_pixel_scale,(d.cy-cy0)/control_pixel_scale,
                                  d.w/control_pixel_scale,d.h/control_pixel_scale,
                                  (d.cx-cx0)/control_pixel_scale,(ty-cy0)/control_pixel_scale,
                                  d.conf,d.class_id,priority(d.class_id)});
            if(ballistic.enabled())ballistic_boxes.push_back(&d);
        }
        auto now=std::chrono::steady_clock::now();
        auto camera=own_motion_ledger().at(shift_ms(now,-double(l_est*PRED_L_COMP)));
        auto scale=own_motion_scale();
        const bool ballistic_switch=ballistic_selection!=previous_ballistic_selection;
        const bool spray_switch=spray_body!=previous_spray_body;
        const bool spray_class_switch=spray_has_body!=previous_spray_has_body;
        if(scale.x!=previous_scale.x||scale.y!=previous_scale.y||frame_ads!=previous_ads||ballistic_switch||
           hip_continuous!=previous_hip_continuous||spray_class_switch)target_lock=TargetLock{};
        previous_hip_continuous=hip_continuous;
        previous_spray_body=spray_body;
        previous_spray_has_body=spray_has_body;
        previous_ads=frame_ads;
        previous_scale=scale;
        previous_ballistic_selection=ballistic_selection;
        bool engaged=g_aim_tracking.load()&&!cal_collecting;
        const auto reference=g_recoil_reference.load();
        const HeadSupport support{options.support_head_class,2*nominal_period_ms,supporting_bodies};
        AimSelection selection=target_lock.select(candidates,
            std::chrono::duration<double,std::milli>(now.time_since_epoch()).count(),
            engaged,fov_r/coordinate_scale,KEEP_ALIVE_MS,
            scale.x*double(camera.first),scale.y*double(camera.second),est.fvx,est.fvy,
            options.fast_association?max_v:0,
            reference.x/coordinate_scale+reticle.x/control_pixel_scale,
            reference.y/coordinate_scale+reticle.y/control_pixel_scale,
            observe_support?&support:nullptr);
        FireDetection fire;
        fire.reticle_x=reticle.x/control_pixel_scale;
        fire.reticle_y=reticle.y/control_pixel_scale;
        fire.ballistic_selection=ballistic_selection;
        fire.cs2_faction=cs2_faction;
        fire.ballistic_enabled=ballistic.enabled();
        if(selection.index>=0){
            const auto& c=candidates[selection.index];found=true;
            fire.sequence=uint64_t(total_frames);
            fire.cx=c.cx;fire.cy=c.cy;fire.w=c.w;fire.h=c.h;
            fire.aim_x=c.dx;fire.aim_y=c.dy;fire.confidence=c.confidence;
            fire.enemy=enemy_class(c.class_id);
            fire.continuous_hip=hip_continuous;
            fire.ai=c.class_id==options.auto_fire_ai_class;
            const int fire_body=options.cs2_factions.enabled()?options.cs2_factions.body(cs2_faction&1):
                                options.auto_fire_body_class;
            fire.body=c.class_id==fire_body;
            if(frame_ads&&(options.tracking_lead.body(c.class_id)||options.tracking_lead.head(c.class_id))){
                fire.tracking_height_px=c.h*coordinate_scale;
                fire.tracking_lead_ms=options.tracking_lead.horizon(c.class_id,fire.tracking_height_px);
            }
            if(ballistic.enabled()&&frame_ads&&(c.class_id==options.ballistic_body_class||c.class_id==options.ballistic_head_class)){
                const auto& target=*ballistic_boxes[selection.index];
                float body_height=0;
                if(ballistic_body_needed){
                    const float top=letterbox?0:m_off_y, bottom=letterbox?cap_h:m_off_y+ih;
                    const float left=letterbox?0:m_off_x, right=letterbox?cap_w:m_off_x+iw;
                    for(const auto& d:filtered){
                        if(d.class_id!=options.ballistic_body_class||d.h<=0||d.w<=0||
                           d.cy-d.h*.5f<=top||d.cy+d.h*.5f>=bottom||
                           d.cx-d.w*.5f<=left||d.cx+d.w*.5f>=right)continue;
                        if(c.class_id==options.ballistic_body_class){if(&d!=&target)continue;}
                        else if(std::abs(d.cx-target.cx)>d.w*.5f||target.cy>d.cy||
                                target.cy+target.h<d.cy-d.h*.5f)continue;
                        if(body_height>0){body_height=0;break;} // Ambiguous head/body pairing.
                        body_height=d.h*source_per_wire;
                    }
                }
                const auto predicted=ballistic.predict(body_height,pc_input?options.pc_desktop_height:cam_h);
                fire.ballistic_distance_m=predicted.distance_m;
                fire.ballistic_lift=predicted.lift_px/coordinate_scale;
            }
            best_dx=c.dx;best_dy=c.dy;best_class=c.class_id;best_conf=c.confidence;
        }
        if (!filtered.empty()) ++detected_frames;
        if (found) ++target_frames;
        if (options.diagnostics&&(found||total_frames==1||total_frames%30==0)) {
            printf("DET frame=%ld boxes=%zu target=%d class=%d conf=%.4f dx=%.2f dy=%.2f\n",
                   total_frames,filtered.size(),found,best_class,best_conf,best_dx,best_dy);
            fflush(stdout);
        }

        // 自身运动换算的账本来源与逐轴比例在 estimator_step 内部按输出模式取
        //   (一次快照, 见 core/estimator.cu)
        bool continued=false;
        if(selection.continue_prediction){
            std::lock_guard<std::mutex> lock(g_target.mtx);
            const auto now_us=pc_steady_us();
            if(g_target.valid&&g_target.fire.sequence&&source_fresh(g_target.source,frame_source.epoch,now_us)){
                // Preserve the last measured head, its age, and the estimator state.
                g_target.fire.sequence=0;
                g_target.fire.reticle_x=fire.reticle_x;g_target.fire.reticle_y=fire.reticle_y;
                g_target.source.valid_until_us=std::min(g_target.source.valid_until_us,
                                                        now_us+int64_t(nominal_period_ms*1000));
                ++supported_head_gaps;
                continued=true;
            }
        }
        const bool pc_ads_reversal=frame_ads&&pc_input&&(options.pc_game_code==1||apex_pc);
        const int64_t observed_x_us=frame_ads&&apex_calibrated_geometry&&!cal_collecting?
            pc_meta.capture_us-apex_ads_capture_response_us:0;
        float dt=continued?0:estimator_step(est,now,found&&engaged,best_dx,best_dy,l_est,max_v,
            selection.reseed||source_reseed||ballistic_switch,ads_only(best_class),&fire,frame_source,
            pc_ads_reversal,observed_x_us,!pc_input&&!obs_input,spray_switch&&!spray_class_switch);
        ++completed_inferences;
        const double proc_this_ms=elapsed_ms(std::chrono::steady_clock::now(),processing_start);
        processing_samples.push_back(proc_this_ms);
        if(!cal_collecting&&proc_this_ms>0.5){
            normal_proc_ring.push_back(proc_this_ms);
            while(normal_proc_ring.size()>120)normal_proc_ring.pop_front();
        }
        if(pc_input)source_age_samples.push_back(double(pc_steady_us()-pc_meta.capture_us)/1000);

        if (cal_collecting) {
            // 640 居中裁切 → 灰度 → 半分辨率 320 相关域 → 3×3 块一维投影相位相关
            //   (先裁切后压缩: 裁切保证标定场居中且与模型解耦, 压缩决定算力; 采样
            //   几何与两方案对照见 core/calib.h 文件头)
            const auto t_smp0=std::chrono::steady_clock::now();
            cv::Mat calibration_image=frame_nv12?cap_img(cv::Rect(0,0,cap_w,cap_h)):cap_img;
            if(pc_input&&source_per_wire!=1)
                cv::resize(calibration_image,calibration_image,cv::Size(options.pc_crop_size,options.pc_crop_size),0,0,cv::INTER_LINEAR);
            const CalCropRect cr=calib_crop_rect(calibration_image.cols,calibration_image.rows);
            const float sample_to_native=float(cr.w)/CALIB_CROP_PX;
            cv::Mat gray,dm;
            if(frame_nv12) gray=calibration_image(cv::Rect(cr.x,cr.y,cr.w,cr.h));
            else cv::cvtColor(calibration_image(cv::Rect(cr.x,cr.y,cr.w,cr.h)),gray,cv::COLOR_BGR2GRAY);
            cv::resize(gray,gray,cv::Size(CALIB_SAMPLE_PX,CALIB_SAMPLE_PX),0,0,cv::INTER_AREA);
            gray.convertTo(dm,CV_32F);
            ++collect_frames;
            if (!prev_dom.empty()&&prev_dom.size()==dm.size()) {
                const CalibSampler::Frame f=sampler.measure(prev_dom,dm);
                if (f.ok[0]||f.ok[1]) {
                    CalibSample smp;
                    smp.t=now; smp.dt_ms=dt;
                    smp.sx=f.shift[0]*sample_to_native; smp.sy=f.shift[1]*sample_to_native;
                    smp.sx_all=f.shift_all[0]*sample_to_native; smp.sy_all=f.shift_all[1]*sample_to_native;
                    for (int a=0;a<2;++a) { smp.ok[a]=f.ok[a]; smp.resp[a]=f.resp[a];
                                            smp.spread[a]=f.spread[a]*sample_to_native;
                                            smp.n_static[a]=f.n_static[a]; }
                    smp.slot=cal_note_sample(smp);       // 在线累计 + 打槽位
                    hist.push_back(smp);
                    while (hist.size()>hist_max) hist.pop_front();
                    ++collect_samples;
                }
            }
            prev_dom=dm;
            collect_ms+=elapsed_ms(std::chrono::steady_clock::now(),t_smp0);
        }

        if (g_calib_request.exchange(false)) {
            // 拟合 (停顿 + 三读数 + HID 逐轴灵敏度; 账本不参与 — 测量完全来自屏幕位移)
            const CalResult cr=cal_fit(cal_mode,hist,g_cal_win.snapshot(),g_cal_win.ads());
            const int done=cal_done_code(cr);
            cal_print_diag(cal_mode,cr,hist.size());
            // 标定期采样率实测 (要求不假设 120fps: 读数分辨率 = ±dt/2, 段跨 = T/dt 帧 —
            //   实测值连同每帧采样耗时一起进日志, 640→320 保帧率的验收点)
            if (collect_frames>0) {
                const double wall=elapsed_ms(std::chrono::steady_clock::now(),cal_t0);
                const double ms=wall/(double)collect_frames;
                const double fps=cam_fps;
                printf("[标定] 采样: 有效样本 %ld / 采集帧 %ld, 均值 %.2fms ≈ %.0ffps "
                       "(采集率 %d fps, 无样本帧 %.1f%%) | 采样耗时 %.2fms/帧 (几何 %d→%d, "
                       "9 块×2 轴一维投影)\n",
                       collect_samples, collect_frames, ms, ms>0?1000.0/ms:0.0, cam_fps,
                       100.0*(1.0-(double)collect_samples/std::max(1.0,(double)collect_frames)),
                       collect_ms/std::max(1.0,(double)collect_frames),
                       std::min(CALIB_CROP_PX,pc_input?options.pc_crop_size:std::min(cap_w,cap_h)), CALIB_SAMPLE_PX);
                fflush(stdout);
            }
            if (done==1) {
                double proc_p50=0.0;
                if (!normal_proc_ring.empty()) {
                    std::vector<double> sorted(normal_proc_ring.begin(),normal_proc_ring.end());
                    std::sort(sorted.begin(),sorted.end());
                    proc_p50=sorted[sorted.size()/2];
                }
                const double operating_ms=std::round((double(cr.l_est)+proc_p50)*10.0)/10.0;
                const double safe_delay_ms=std::clamp(
                    std::max(20.0,std::round((double(cr.l_est)+proc_p50+4.0)*10.0)/10.0),20.0,120.0);
                if (!persist_path.empty()) {
                    // 回写 VAR 名由输出模式在 main 里选好 (三套输出各一格延迟)
                    if (cal_writeback(cal_var,cr,persist_path))
                        std::cout<<"[标定] 已回写 "<<persist_path<<" ("<<cal_var<<")\n";
                    else std::cerr<<"[标定] 回写失败\n"; }
                l_est=float(safe_delay_ms);
                { std::lock_guard<std::mutex> lock(g_target.mtx); g_target.l_est_ms=l_est; }
                int new_spd_x=0,new_spd_y=0;
                if(cal_mode==CAL_MODE_HID){
                    new_spd_x=cal_speed_from_ppc(cr.px_per_count[0],coordinate_scale);
                    new_spd_y=cal_speed_from_ppc(cr.px_per_count[1],coordinate_scale);
                    if(cr.ads){
                        if(new_spd_x>0)g_ads_spd_x.store(new_spd_x);
                        if(new_spd_y>0)g_ads_spd_y.store(new_spd_y);
                    }else{
                        if(new_spd_x>0)g_spd_x.store(new_spd_x);
                        if(new_spd_y>0)g_spd_y.store(new_spd_y);
                    }
                    if(new_spd_x>0||new_spd_y>0){
                        printf("[标定] 已应用%s灵敏度: X=%d Y=%d (坐标缩放 %.4f)\n",
                               cr.ads?"开镜 ADS ":"普通视角 ",
                               new_spd_x>0?new_spd_x:spd_axis(cr.ads,0),
                               new_spd_y>0?new_spd_y:spd_axis(cr.ads,1),
                               (double)coordinate_scale);
                    }
                }
                const bool written=write_calib_profile(cr,proc_p50,new_spd_x,new_spd_y);
                printf("[CALIB_APPLIED] {\"pid\":%d,\"channel_ms\":%.1f,\"proc_ms\":%.2f,\"operating_ms\":%.1f,\"delay_ms\":%.1f,\"speed_mode\":\"%s\",\"speed_x\":%d,\"speed_y\":%d,\"written\":%s}\n",
                       (int)getpid(),(double)cr.l_est,proc_p50,operating_ms,safe_delay_ms,
                       cr.ads?"ads":"hip",new_spd_x,new_spd_y,written?"true":"false");
                fflush(stdout);
            } else std::cout<<"[标定] 失败, 未回写 (无编造的值)\n";
            g_calib_done=done;
        }

        std::string saved_image;
        if (collecting_enabled) {
            bool cd_ok = elapsed_ms(now,last_save) >= cooldown_ms;
            std::string mode;

            if (g_left_down.load() && g_cap_fire.load()) {
                if (g_cap_fire.load() && elapsed_ms(now,last_fire) >= fire_ms) { mode="fire"; last_fire=now; }
                if (g_cap_auto.load() && now>=next_auto) next_auto=now+roll_auto();
            } else {
                if (g_cap_det.load() && found && cd_ok) mode="det";
                if (mode.empty() && g_cap_auto.load() && now>=next_auto && cd_ok) mode="auto";
            }

            if (!mode.empty()) {
                saved_image=make_filepath(out_dir+"/"+mode);
                cv::Mat save_mat=full_frames?frame:cap_img;
                if (frame_nv12) { cv::Mat bgr_tmp; cv::cvtColor(frame,bgr_tmp,cv::COLOR_YUV2BGR_NV12); save_mat=bgr_tmp; }
                enqueue_save(saved_image, save_mat);
                last_save=now; next_auto=now+roll_auto();
                if (mode=="fire") ++n_fire;
                else if (mode=="det") ++n_det;
                else ++n_auto;
                std::cout<<"[SAVE] "<<mode<<"  (fire="<<n_fire<<" det="<<n_det
                         <<" auto="<<n_auto<<" drop="<<g_dropped.load()<<")\n";
            }
        }

        if (telemetry) {
            auto stamp=std::chrono::steady_clock::now();
            auto us=std::chrono::duration_cast<std::chrono::microseconds>(stamp.time_since_epoch()).count();
            telemetry<<"{\"frame\":"<<total_frames<<",\"steady_us\":"<<us
                     <<",\"source_width\":"<<cam_w<<",\"source_height\":"<<cam_h
                     <<",\"preprocess\":"<<std::quoted(options.preprocess)
                     <<",\"image_width\":"<<(full_frames?frame.cols:cap_img.cols)
                     <<",\"image_height\":"<<(full_frames?frame.rows:cap_img.rows)
                     <<",\"processing_ms\":"<<elapsed_ms(stamp,processing_start)
                     <<",\"roi_decode_ms\":"<<roi_decode_ms
                     <<",\"roi_queue_ms\":"<<roi_queue_ms<<",\"roi_dropped_frames\":"<<jpeg_source.dropped()
                     <<",\"input_source\":"<<std::quoted(options.source)
                     <<",\"source_capture_us\":"<<pc_meta.capture_us
                     <<",\"source_age_ms\":"<<(pc_input?double(us-pc_meta.capture_us)/1000:0)
                     <<",\"pc_decode_ms\":"<<pc_meta.decode_ms
                     <<",\"pc_sequence\":"<<pc_meta.sequence
                     <<",\"native_roi_size\":"<<(pc_input?options.pc_crop_size:cap_w)
                     <<",\"wire_to_native\":"<<source_per_wire
                     <<",\"pc_received\":"<<pc_source.received()<<",\"pc_dropped\":"<<pc_source.dropped()
                     <<",\"pc_expired\":"<<pc_source.expired()<<",\"pc_crc_errors\":"<<pc_source.crc_errors()
                     <<",\"coordinate_scale\":"<<coordinate_scale
                     <<",\"cuda_graph\":"<<(inference_graph.active()?"true":"false")
                     <<",\"reticle_found\":"<<(reticle.found?"true":"false")
                     <<",\"reticle_confidence\":"<<reticle.confidence
                     <<",\"reticle_dx_wire\":"<<reticle.x<<",\"reticle_dy_wire\":"<<reticle.y
                     <<",\"target\":"<<(found?"true":"false")<<",\"target_class\":"<<best_class
                     <<",\"confidence\":"<<best_conf<<",\"dx\":"<<best_dx<<",\"dy\":"<<best_dy
                     <<",\"delay_ms\":"<<l_est<<",\"image\":"<<std::quoted(saved_image)<<",\"boxes\":[";
            bool first=true;
            for (const auto& d:filtered) {
                if (!first) telemetry<<',';first=false;
                telemetry<<"{\"class\":"<<d.class_id<<",\"conf\":"<<d.conf
                         <<",\"cx\":"<<d.cx+crop_x<<",\"cy\":"<<d.cy+crop_y
                         <<",\"w\":"<<d.w<<",\"h\":"<<d.h<<'}';
            }
            telemetry<<"]}\n";
        }
        if (preview) {
            cv::Mat preview_img=frame;
            if (frame_nv12) { cv::Mat bgr_tmp; cv::cvtColor(frame,bgr_tmp,cv::COLOR_YUV2BGR_NV12); preview_img=bgr_tmp; }
            for (auto& d:filtered) {
                cv::Rect box((int)(d.cx-d.w*.5f+crop_x),(int)(d.cy-d.h*.5f+crop_y),(int)d.w,(int)d.h);
                box&=cv::Rect(0,0,cam_w,cam_h);
                cv::rectangle(preview_img,box,cv::Scalar(0,255,0),2);
                float ty=aim_point_y(d,offset(d.class_id,y_off_pct),pixel_shift(d.class_id)/source_per_wire,min_height(d.class_id)/source_per_wire)+crop_y;
                cv::drawMarker(preview_img,cv::Point((int)(d.cx+crop_x),(int)ty),
                               cv::Scalar(0,0,255),cv::MARKER_CROSS,10,2);
            }
            if (collecting_enabled) {
                char st[128];
                snprintf(st,sizeof(st),"fire:%ld det:%ld auto:%ld drop:%ld%s",
                         n_fire,n_det,n_auto,g_dropped.load(),g_left_down.load()?" [FIRE]":"");
                cv::putText(preview_img,st,cv::Point(10,30),cv::FONT_HERSHEY_SIMPLEX,0.6,
                            g_left_down.load()?cv::Scalar(0,0,255):cv::Scalar(0,255,0),2);
            }
            cv::imshow("Aimbot",preview_img);
            if (cv::waitKey(1)==27) { global_running=false; break; }
        }
        if (options.max_frames>0&&total_frames>=options.max_frames) { global_running=false; break; }
    }

    pc_source.close();obs_source.close();jpeg_source.close();cap.release();inference_graph.close();reticle_graph.close();
    printf("[DETECT_SUMMARY] frames=%ld detected_frames=%ld target_frames=%ld fps=%.2f\n",
           total_frames,detected_frames,target_frames,
           total_frames*1000.0/std::max(1.0,elapsed_ms(std::chrono::steady_clock::now(),t_start)));
    if (preview) cv::destroyAllWindows();
    CHECK_CUDA(cudaStreamDestroy(stream));
    CHECK_CUDA(cudaFreeHost(h_out));
    CHECK_CUDA(cudaFree(d_in)); CHECK_CUDA(cudaFree(d_out));
    if (mapped_bgr) { CHECK_CUDA(cudaFreeHost(h_bgr)); } else { CHECK_CUDA(cudaFree(d_bgr)); }
    if (d_reticle_bgr) CHECK_CUDA(cudaFree(d_reticle_bgr));
    if (d_model_bgr!=d_bgr) CHECK_CUDA(cudaFree(d_model_bgr));
    if (collecting_enabled)
        std::cout<<"采集统计: fire="<<n_fire<<" det="<<n_det<<" auto="<<n_auto
                 <<" dropped="<<g_dropped.load()<<"\n";
    std::cout<<"AI 线程已退出\n";
}
