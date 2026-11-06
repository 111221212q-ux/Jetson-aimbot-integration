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

#include <algorithm>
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
#include <thread>
#include <vector>

#include <cuda_fp16.h>

#include "core/calib.h"
#include "core/estimator.h"
#include "core/state.h"
#include "core/trt.h"
#include "core/target_lock.h"
#include "core/jpeg_roi.h"
#include "io/jpeg_reader.h"
#include "io/pc_reader.h"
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
    int cap_w=pc_input?cam_w:letterbox?cam_w:std::max(CAP_SIZE,iw), cap_h=pc_input?cam_h:letterbox?cam_h:std::max(CAP_SIZE,ih);
    if (iw<=0||ih<=0||cap_w>cam_w||cap_h>cam_h) { fail("Unsupported model input geometry"); return; }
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
    for(int c:options.ads_classes)if(c<0||c>=nclass||std::find(options.classes.begin(),options.classes.end(),c)==options.classes.end()){
        fail("ADS-only classes must belong to the target set");return;
    }
    bool frame_ads=false;
    auto ads_only=[&](int c){return std::find(options.ads_classes.begin(),options.ads_classes.end(),c)!=options.ads_classes.end();};
    auto allowed=[&](int c) { return targetClassAllowed(c,options.classes,options.ads_classes,frame_ads); };
    auto priority=[&](int c) { return int(std::find(options.classes.begin(),options.classes.end(),c)-options.classes.begin()); };
    auto offset=[&](int c,float fallback) { int p=priority(c); return p<int(options.offsets.size())?options.offsets[p]:fallback; };
    auto pixel_shift=[&](int c) { int p=priority(c); return p<int(options.offset_pixels.size())?options.offset_pixels[p]:0.0f; };
    auto min_height=[&](int c) { int p=priority(c); return p<int(options.offset_min_heights.size())?options.offset_min_heights[p]:0.0f; };
    std::cout<<"模型: "<<(end2end?"端到端":yolov5?"YOLOv5":"YOLOv8/11")
             <<" "<<iw<<"x"<<ih;
    std::cout<<" "<<nclass<<"类";
    std::cout<<"\n";

    size_t ivol=volume(real_in),ovol=volume(out_dims);
    size_t ibytes=ivol*elemSize(in_dt),obytes=ovol*elemSize(out_dt);
    size_t bgr_bytes=(size_t)cap_w*cap_h*3;
    void *d_in=nullptr,*d_out=nullptr,*d_bgr=nullptr,*d_model_bgr=nullptr,*h_out=nullptr;
    CHECK_CUDA(cudaMalloc(&d_in,ibytes)); CHECK_CUDA(cudaMalloc(&d_out,obytes));
    CHECK_CUDA(cudaMalloc(&d_bgr,bgr_bytes));
    bool need_crop=(iw!=cap_w||ih!=cap_h);
    if (need_crop) CHECK_CUDA(cudaMalloc(&d_model_bgr,(size_t)iw*ih*3));
    else d_model_bgr=d_bgr;
    int m_off_x=(cap_w-iw)/2, m_off_y=(cap_h-ih)/2;
    CHECK_CUDA(cudaHostAlloc(&h_out,obytes,cudaHostAllocDefault));
    std::vector<float> ofbuf; if (out_dt==nvinfer1::DataType::kHALF) ofbuf.resize(ovol);
    cudaStream_t stream; CHECK_CUDA(cudaStreamCreate(&stream));
    ctx->setTensorAddress(in_name.c_str(),d_in);
    ctx->setTensorAddress(out_name.c_str(),d_out);
    TrtGraph inference_graph;

    int crop_x=(cam_w-cap_w)/2, crop_y=(cam_h-cap_h)/2;
    std::string base="v4l2src device="+cam_dev+" ! video/x-raw,format=NV12,width="
        +std::to_string(cam_w)+",height="+std::to_string(cam_h)+",framerate="
        +std::to_string(cam_fps)+"/1 ! ";
    std::string full_pipe=base+"nvvidconv ! video/x-raw,format=BGRx ! videoconvert "
        "! video/x-raw,format=BGR ! appsink drop=true max-buffers=1 sync=false";
    std::string crop_pipe=base+"nvvidconv left="+std::to_string(crop_x)
        +" right="+std::to_string(crop_x+cap_w)+" top="+std::to_string(crop_y)
        +" bottom="+std::to_string(crop_y+cap_h)+" ! video/x-raw,width="+std::to_string(cap_w)
        +",height="+std::to_string(cap_h)+",format=BGRx ! videoconvert "
        "! video/x-raw,format=BGR ! appsink drop=true max-buffers=1 sync=false";

    cv::VideoCapture cap;
    JpegRoiReader jpeg_source(global_running,TARGET_STALE_MS);
    PcFrameReader pc_source(global_running,g_pc_source_epoch,options.pc_max_age_ms,
                            "192.168.55.100",uint32_t(options.pc_game_code));
    bool jpeg_roi=!pc_input&&options.mjpeg_roi&&options.format=="MJPG"&&!letterbox&&!preview&&
                  !collecting_enabled&&options.video.empty();
    bool full_frames=letterbox||preview||options.format!="NV12"||!options.video.empty();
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
    else if (!options.video.empty()) cap.open(options.video,cv::CAP_FFMPEG);
    else if (options.format=="MJPG"||options.format=="YUY2") {
        std::string pipe="v4l2src device="+cam_dev+" ! ";
        pipe+=options.format=="MJPG"?"image/jpeg":"video/x-raw,format=YUY2";
        pipe+=",width="+std::to_string(cam_w)+",height="+std::to_string(cam_h)+",framerate="+std::to_string(cam_fps)+"/1 ! ";
        if (options.format=="MJPG") pipe+="jpegdec ! ";
        pipe+="videoconvert ! video/x-raw,format=BGR ! appsink drop=true max-buffers=1 sync=false";
        mjpeg_full_pipe=pipe;
        if(jpeg_roi){
            std::string compressed="v4l2src device="+cam_dev+" ! image/jpeg,width="+
                std::to_string(cam_w)+",height="+std::to_string(cam_h)+",framerate="+
                std::to_string(cam_fps)+"/1 ! appsink drop=true max-buffers=1 sync=false";
            if(jpeg_source.open(compressed,cam_w,cam_h,cv::Rect(crop_x,crop_y,cap_w,cap_h))){
                full_frames=false;std::cout<<"[JPEG] asynchronous native-pixel ROI decode; latest frame only\n";}
            else{jpeg_roi=false;cap.open(pipe,cv::CAP_GSTREAMER);}
        }else cap.open(pipe,cv::CAP_GSTREAMER);
    } else cap.open(full_frames?full_pipe:crop_pipe, cv::CAP_GSTREAMER);
    if (!pc_input&&!jpeg_roi&&!cap.isOpened()) { fail("Cannot open capture source"); return; }
    if (preview) cv::namedWindow("Aimbot",cv::WINDOW_AUTOSIZE);
    const std::string source_name=pc_input?"PC "+std::to_string(options.pc_crop_size)+"→"+std::to_string(cam_w):cam_dev;
    std::cout<<"✅ AI 线程已启动 ("<<cam_fps<<" fps, "<<source_name<<")\n";

    EstimatorState est;
    TargetLock target_lock;
    bool previous_ads=ads_down();
    bool previous_hip_continuous=false;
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
    int64_t previous_capture_us=0;
    auto invalidate_source=[&]{
        std::lock_guard<std::mutex> lock(g_target.mtx);
        g_target.valid=false;g_target.fire=FireDetection{};
    };
    auto pipeline_at=std::chrono::steady_clock::now();
    uint64_t reported_input=0,reported_inferences=0,completed_inferences=0;
    std::vector<double> processing_samples,source_age_samples;
    auto report_pipeline=[&]{
        auto stamp=std::chrono::steady_clock::now();
        double seconds=std::chrono::duration<double>(stamp-pipeline_at).count();
        // Match the console's existing two-second resource sampling interval.
        if(seconds<2)return;
        uint64_t input_count=pc_input?pc_source.received():uint64_t(total_frames);
        auto quantile=[](std::vector<double> values,double q){
            if(values.empty())return 0.0;std::sort(values.begin(),values.end());
            return values[size_t(q*(values.size()-1))];
        };
        std::ostringstream out;
        out<<"[PIPELINE] {\"pid\":"<<getpid()<<",\"source\":"<<std::quoted(options.source)
           <<",\"connected\":"<<((pc_input?pc_source.connected():cap.isOpened())?"true":"false")
           <<",\"input_fps\":"<<(input_count-reported_input)/seconds
           <<",\"inference_fps\":"<<(completed_inferences-reported_inferences)/seconds
           <<",\"processing_ms_p50\":"<<quantile(processing_samples,.5)
           <<",\"processing_ms_p95\":"<<quantile(processing_samples,.95)
           <<",\"source_age_ms_p50\":"<<quantile(source_age_samples,.5)
           <<",\"source_age_ms_p95\":"<<quantile(source_age_samples,.95)
           <<",\"received\":"<<pc_source.received()<<",\"latest_drops\":"<<pc_source.dropped()
           <<",\"expired\":"<<pc_source.expired()<<",\"crc_errors\":"<<pc_source.crc_errors()
           <<",\"input_size\":"<<iw<<",\"native_roi_size\":"<<(pc_input?options.pc_crop_size:cap_w)
           <<",\"source_epoch\":"<<(pc_input?g_pc_source_epoch.load():0)
           <<",\"max_frame_age_ms\":"<<(pc_input?options.pc_max_age_ms:0)
           <<",\"cuda_graph\":"<<(inference_graph.active()?"true":"false")<<"}";
        std::cout<<out.str()<<"\n";
        processing_samples.clear();source_age_samples.clear();
        pipeline_at=stamp;reported_input=input_count;reported_inferences=completed_inferences;
    };

    while (global_running) {
        report_pipeline();
        frame_ads=ads_down();
        double roi_decode_ms=0,roi_queue_ms=0;
        PcFrameMeta pc_meta;SourceStamp frame_source;bool source_reseed=false;
        bool received=pc_input?pc_source.read(frame,pc_meta):
            (jpeg_roi?jpeg_source.read(frame,roi_decode_ms,roi_queue_ms):cap.read(frame));
        if (!received) {
            if(pc_input){
                // The control tick independently checks the source's epoch/deadline.
                // A missing sender never tears down physical mouse passthrough.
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
            if(source_reseed){est=EstimatorState{};target_lock=TargetLock{};previous_capture_us=0;}
            previous_source_epoch=frame_source.epoch;
            frame_source.period_ms=previous_capture_us>0?
                std::clamp(float(pc_meta.capture_us-previous_capture_us)/1000,1.0f,100.0f):1000.0f/cam_fps;
        }
        const auto processing_start=std::chrono::steady_clock::now();
        ++total_frames;
        if (frame.cols!=(full_frames?cam_w:cap_w)||frame.rows!=(full_frames?cam_h:cap_h)) {
            fail("Capture geometry differs from configured source dimensions"); break;
        }
        const float conf_thr=g_conf_thr.load(), y_off_pct=g_y_off_pct.load(),
                    fov_r=g_fov_radius.load(), max_v=g_max_v.load();

        ++fps_cnt;
        auto fps_now=std::chrono::steady_clock::now();
        double fps_dt=std::chrono::duration<double>(fps_now-fps_t0).count();
        if (fps_dt>=60.0) { std::cout<<"[AI FPS] "<<(int)(fps_cnt/fps_dt)<<" fps (上限 "
                            <<cam_fps<<")\n"; fps_cnt=0; fps_t0=fps_now; }

        cap_img=(full_frames&&!letterbox)?frame(cv::Rect(crop_x,crop_y,cap_w,cap_h)):frame;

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
        if (!cal_collecting) {
        if (letterbox) {
            model_image=cv::Mat(ih,iw,CV_8UC3,cv::Scalar(114,114,114));
            cv::resize(cap_img,model_image(cv::Rect(lb_x,lb_y,lb_w,lb_h)),cv::Size(lb_w,lb_h));
            CHECK_CUDA(cudaMemcpy2DAsync(d_model_bgr,(size_t)iw*3,model_image.data,model_image.step,
                         (size_t)iw*3,ih,cudaMemcpyHostToDevice,stream));
        } else {
        CHECK_CUDA(cudaMemcpy2DAsync(d_bgr,(size_t)cap_w*3,
                     cap_img.data,cap_img.step,
                     (size_t)cap_w*3,cap_h,cudaMemcpyHostToDevice,stream));
        if (need_crop) {
            const uint8_t* src=(const uint8_t*)d_bgr+(size_t)m_off_y*cap_w*3+m_off_x*3;
            CHECK_CUDA(cudaMemcpy2DAsync(d_model_bgr,(size_t)iw*3,
                         src,(size_t)cap_w*3,
                         (size_t)iw*3,ih,cudaMemcpyDeviceToDevice,stream));
        }
        }
        auto inference_body=[&]{
            launchPreprocess((const uint8_t*)d_model_bgr,d_in,iw,ih,
                             in_dt==nvinfer1::DataType::kFLOAT,stream);
            if(!ctx->enqueueV3(stream))return false;
            return cudaMemcpyAsync(h_out,d_out,obytes,cudaMemcpyDeviceToHost,stream)==cudaSuccess;
        };
        if(!inference_graph.run(stream,options.cuda_graph,inference_body)){fail("TensorRT execution failed");break;}
        CHECK_CUDA(cudaStreamSynchronize(stream));

        const float* od=nullptr;
        if (out_dt==nvinfer1::DataType::kFLOAT) od=(const float*)h_out;
        else { auto* ho=(const __half*)h_out;
               for (size_t i=0;i<ovol;++i) ofbuf[i]=__half2float(ho[i]); od=ofbuf.data(); }

        std::vector<Detection> raw;
        for (int i=0;i<ol.num;++i) {
            Detection d;
            if (end2end) {
                if(!decodeEndToEnd(od,ol,i,nclass,conf_thr,d)||!allowed(d.class_id))continue;
            } else if (yolov5) {
                float obj=outVal(od,ol,4,i),mc=0;int ci=-1;
                for(int c=0;c<nclass;++c){float s=obj*outVal(od,ol,5+c,i);if(s>mc){mc=s;ci=c;}}
                if(mc<conf_thr||!allowed(ci))continue;
                d.cx=outVal(od,ol,0,i);d.cy=outVal(od,ol,1,i);
                d.w=outVal(od,ol,2,i);d.h=outVal(od,ol,3,i);d.conf=mc;d.class_id=ci;
            } else {
                float mc=0;int ci=-1;
                for(int c=0;c<nclass;++c){float s=outVal(od,ol,4+c,i);if(s>mc){mc=s;ci=c;}}
                if(mc<conf_thr||!allowed(ci))continue;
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

        float best_dx=0,best_dy=0; bool found=false;
        int best_class=-1;
        float best_conf=0;
        std::vector<AimCandidate> candidates;
        const bool hip_continuous=g_hip_continuous.load();
        auto enemy_class=[&](int id){
            const auto& classes=options.auto_fire_classes;
            return std::find(classes.begin(),classes.end(),id)!=classes.end();
        };
        if (!cal_collecting)
        for (auto& d:filtered) {
            if (d.w<=0||d.h<=0||(!ads_down()&&ads_only(d.class_id))) continue;
            if (hip_continuous&&!enemy_class(d.class_id)) continue;
            float ty=aim_point_y(d,offset(d.class_id,y_off_pct),pixel_shift(d.class_id)/source_per_wire,min_height(d.class_id)/source_per_wire);
            // Keep calibrated controller/threshold units while the model sees
            // every native pixel. FOV alone is explicitly a native-pixel radius.
            candidates.push_back({(d.cx-cx0)/control_pixel_scale,(d.cy-cy0)/control_pixel_scale,
                                  d.w/control_pixel_scale,d.h/control_pixel_scale,
                                  (d.cx-cx0)/control_pixel_scale,(ty-cy0)/control_pixel_scale,
                                  d.conf,d.class_id,priority(d.class_id)});
        }
        auto now=std::chrono::steady_clock::now();
        auto camera=own_motion_ledger().at(shift_ms(now,-double(l_est*PRED_L_COMP)));
        auto scale=own_motion_scale();
        if(scale.x!=previous_scale.x||scale.y!=previous_scale.y||frame_ads!=previous_ads||
           hip_continuous!=previous_hip_continuous)target_lock=TargetLock{};
        previous_hip_continuous=hip_continuous;
        previous_ads=frame_ads;
        previous_scale=scale;
        bool engaged=g_aim_tracking.load()&&!cal_collecting;
        const auto reference=g_recoil_reference.load();
        AimSelection selection=target_lock.select(candidates,
            std::chrono::duration<double,std::milli>(now.time_since_epoch()).count(),
            engaged,fov_r/coordinate_scale,KEEP_ALIVE_MS,
            scale.x*double(camera.first),scale.y*double(camera.second),est.fvx,est.fvy,
            options.fast_association?max_v:0,reference.x/coordinate_scale,reference.y/coordinate_scale);
        FireDetection fire;
        if(selection.index>=0){
            const auto& c=candidates[selection.index];found=true;
            fire.sequence=uint64_t(total_frames);
            fire.cx=c.cx;fire.cy=c.cy;fire.w=c.w;fire.h=c.h;
            fire.aim_x=c.dx;fire.aim_y=c.dy;fire.confidence=c.confidence;
            fire.enemy=enemy_class(c.class_id);
            fire.continuous_hip=hip_continuous;
            fire.ai=c.class_id==options.auto_fire_ai_class;
            fire.body=c.class_id==options.auto_fire_body_class;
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
        float dt=estimator_step(est,now,found&&engaged,best_dx,best_dy,l_est,max_v,
            selection.reseed||source_reseed,ads_only(best_class),&fire,frame_source);
        ++completed_inferences;
        processing_samples.push_back(elapsed_ms(std::chrono::steady_clock::now(),processing_start));
        if(pc_input)source_age_samples.push_back(double(pc_steady_us()-pc_meta.capture_us)/1000);

        if (cal_collecting) {
            // 640 居中裁切 → 灰度 → 半分辨率 320 相关域 → 3×3 块一维投影相位相关
            //   (先裁切后压缩: 裁切保证标定场居中且与模型解耦, 压缩决定算力; 采样
            //   几何与两方案对照见 core/calib.h 文件头)
            const auto t_smp0=std::chrono::steady_clock::now();
            cv::Mat calibration_image=cap_img;
            if(pc_input&&source_per_wire!=1)
                cv::resize(cap_img,calibration_image,cv::Size(options.pc_crop_size,options.pc_crop_size),0,0,cv::INTER_LINEAR);
            const CalCropRect cr=calib_crop_rect(calibration_image.cols,calibration_image.rows);
            const float sample_to_native=float(cr.w)/CALIB_CROP_PX;
            cv::Mat gray,dm;
            cv::cvtColor(calibration_image(cv::Rect(cr.x,cr.y,cr.w,cr.h)),gray,cv::COLOR_BGR2GRAY);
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
            // 拟合 (停顿 + 三读数; 账本不参与 — 测量完全来自屏幕位移), 诊断与回写
            //   都在 io/calib_run.cu 里 (hid 与手柄两种通道同一份口径)
            const CalResult cr=cal_fit(cal_mode,hist,g_cal_win.snapshot());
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
                if (!persist_path.empty()) {
                    // 回写 VAR 名由输出模式在 main 里选好 (三套输出各一格延迟)
                    if (cal_writeback(cal_var,cr,persist_path))
                        std::cout<<"[标定] 已回写 "<<persist_path<<" ("<<cal_var<<")\n";
                    else std::cerr<<"[标定] 回写失败\n"; }
                l_est=cr.l_est;      // 只标延迟: 唯一进运行态的标定量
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
                enqueue_save(saved_image, full_frames?frame:cap_img);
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
            for (auto& d:filtered) {
                cv::Rect box((int)(d.cx-d.w*.5f+crop_x),(int)(d.cy-d.h*.5f+crop_y),(int)d.w,(int)d.h);
                box&=cv::Rect(0,0,cam_w,cam_h);
                cv::rectangle(frame,box,cv::Scalar(0,255,0),2);
                float ty=aim_point_y(d,offset(d.class_id,y_off_pct),pixel_shift(d.class_id)/source_per_wire,min_height(d.class_id)/source_per_wire)+crop_y;
                cv::drawMarker(frame,cv::Point((int)(d.cx+crop_x),(int)ty),
                               cv::Scalar(0,0,255),cv::MARKER_CROSS,10,2);
            }
            if (collecting_enabled) {
                char st[128];
                snprintf(st,sizeof(st),"fire:%ld det:%ld auto:%ld drop:%ld%s",
                         n_fire,n_det,n_auto,g_dropped.load(),g_left_down.load()?" [FIRE]":"");
                cv::putText(frame,st,cv::Point(10,30),cv::FONT_HERSHEY_SIMPLEX,0.6,
                            g_left_down.load()?cv::Scalar(0,0,255):cv::Scalar(0,255,0),2);
            }
            cv::imshow("Aimbot",frame);
            if (cv::waitKey(1)==27) { global_running=false; break; }
        }
        if (options.max_frames>0&&total_frames>=options.max_frames) { global_running=false; break; }
    }

    pc_source.close();jpeg_source.close();cap.release();inference_graph.close();
    printf("[DETECT_SUMMARY] frames=%ld detected_frames=%ld target_frames=%ld fps=%.2f\n",
           total_frames,detected_frames,target_frames,
           total_frames*1000.0/std::max(1.0,elapsed_ms(std::chrono::steady_clock::now(),t_start)));
    if (preview) cv::destroyAllWindows();
    CHECK_CUDA(cudaStreamDestroy(stream));
    CHECK_CUDA(cudaFreeHost(h_out));
    CHECK_CUDA(cudaFree(d_in)); CHECK_CUDA(cudaFree(d_out)); CHECK_CUDA(cudaFree(d_bgr));
    if (d_model_bgr!=d_bgr) CHECK_CUDA(cudaFree(d_model_bgr));
    if (collecting_enabled)
        std::cout<<"采集统计: fire="<<n_fire<<" det="<<n_det<<" auto="<<n_auto
                 <<" dropped="<<g_dropped.load()<<"\n";
    std::cout<<"AI 线程已退出\n";
}
