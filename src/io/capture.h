// ============================================================================
//  capture.h — AI 采集/推理线程: GStreamer (NV12→BGRx→BGR appsink) 采集 →
//    CUDA 预处理 → TensorRT 推理 → 目标筛选 → estimator_step 估计并发布
//    g_target (自身运动换算的账本来源与逐轴比例由估计器按输出模式取); 标定采样
//    (640 居中裁切 → 320 相关域 → 块一维投影相位相关) 与拟合/延迟回写 (-S, VAR 名由
//    调用方按输出模式给: HID_L_EST / PAD_L_EST / P5G_L_EST), 三源截图采集与预览绘制。
//    标定期整条推理链跳过 (标定不需要检测, 省下的算力付相关的账), 见 capture.cu。
// ============================================================================

#pragma once

#include <string>
#include <atomic>
#include <vector>

#include "io/calib_run.h"      // CalMode (激励计划/注入单位) 与 CAL_VAR_* (回写 VAR 名)

struct CaptureOptions {
    std::string source="camera",pc_bind="192.168.55.1";
    int pc_port=18804,pc_desktop_width=2560,pc_desktop_height=1440,pc_game_code=1,pc_crop_size=640;
    float pc_max_age_ms=40,pc_coordinate_scale=1;
    bool cuda_graph=false;
    std::string format = "NV12";
    std::string preprocess = "crop";
    std::string output_format = "auto";
    std::string video;
    std::vector<int> classes;
    std::vector<int> ads_classes;
    std::vector<int> auto_fire_classes;
    int auto_fire_ai_class=-1,auto_fire_body_class=-1;
    std::vector<float> offsets;
    std::vector<float> offset_pixels;
    std::vector<float> offset_min_heights;
    int expected_classes = 0;
    int max_frames = 0;
    bool diagnostics = false;
    std::string telemetry;
    int source_width=1920,source_height=1080;
    bool mjpeg_roi=false;
    bool fast_association=false;
};

// Nonzero on capture/model failure; EOF and a completed bounded run are successful.
inline std::atomic<bool> capture_failed{false};

void ai_thread(std::string model_path, int target_cls,
               std::string cam_dev, int cam_fps, bool preview,
               float init_l, std::string persist_path, const char* cal_var,
               CalMode cal_mode,
               std::string out_dir, int fire_ms, double auto_s,
               int cooldown_ms, int jpeg_quality, CaptureOptions options);
