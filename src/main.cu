// ============================================================================
//  aimbot — AI 视觉自瞄 (鼠标透传式) + 可选训练数据采集
//
//  链路: 采集卡 (UVC 1080p NV12, -d 按名字选择) → GStreamer nvvidconv
//        → CUDA 预处理 → TensorRT YOLO 检测 → alpha-beta 目标跟踪
//        → 控制律 (极点配置 PI + type-2 速度前馈) → USB raw_gadget 鼠标透传
//
//  控制律: 收敛带宽 wn 由标定延迟 L 自动导出 (wn=(90°−PM)π/180/L, PM=50°, 免手调),
//    ζ=1 临界阻尼; type-2 速度前馈 (FF_GAIN_VAL=1) 补匀速跟踪零拖尾; 创新均值反演 â
//    修正 α-β 对加速目标的结构性滞后 (重建抑制/自身活动门/显著性地板三重门控, 无加速
//    时 â≡0 指令流与纯 PI+FF 一致)。结构参数为头部常量, 详见 arena/laws/ff_pi_acc.py
//    与 AGENTS.md。
//
//  采集 (可选): 传 -o 输出目录即开启, 按三源触发自动截图 (开火 / 检测 / 定时),
//    截图 = 模型输入同款中心裁剪, 按来源分子目录, 异步写盘不阻塞推理。不传 -o 则纯自瞄。
//    三源各有独立开关 (-e, 热参 cap_fire/cap_det/cap_auto), 间隔参数见 -F/-A/-C。
//
//  鼠标接管: -a n (或热参 aim=0) 时固件纯透传真实鼠标 — 不注入任何移动, 检测/采集照常。
//    模型未完善但需要采集数据时的运行形态; aim=1 即恢复控制输出。
//
//  手柄模式 (-M pad / -M p5g, 与鼠标模式互斥): 物理手柄 (Xbox 布局) 全透传 (按键/
//    摇杆/扳机模拟量 1:1, 扳机只有"是否触发自瞄"的判定过阈值), 控制律期望速度按
//    **逐轴有效满偏屏速**折算成右摇杆注入偏转, 与人类通道径向合并 (±满偏钳制);
//    摇杆账本 Σ(偏转·ms) 供估计器/律的自身运动补偿 (按轴换算回像素)。合并后的最终
//    逻辑态经发布点交给输出后端 —— 两种手柄模式共用整条输入/合并/标定链, 只有后端
//    不同: pad 以 raw_gadget 呈现微软有线 360 手柄 (0x045E/0x028E) 给宿主 (宿主侧即
//    XInput 手柄, 见 io/pad_xinput); p5g 面向 PS5, 呈现 P5 General 加密狗形态的 HID
//    手柄 (0x2B81/0x0101) 并把一枚真加密狗插在本机口上作签名协处理器 — 每份报告
//    先交它签名, 只把它返回的字节发上线 (见 io/pad_p5g)。
//
//  热参数: UDP 127.0.0.1 上的极小本地控制通道 (白名单 t/y/x/fov/padthr/spdx/spdy/
//    adsspdx/adsspdy/k/aim/cap_*, 固件侧强制钳制), webui 保存后即时生效不重启;
//    结构常量仍为编译期; 白名单里的延迟与速度刻度是人手输入, 不是律的常数。

//
//  标定: 只标**环路延迟 L**。hid = 鼠标双侧键长按 5 秒; 手柄模式 = L3+R3 长按 5 秒
//    或 webui 的「开始标定」按钮 (热参 padcalib=1)。激励期程序独占注入通道 (手柄
//    模式整只手柄归中, 按键照旧透传), 每段行程到位即停 + 段后停顿, 停顿里给出
//    三个独立读数 (尾迹和 = 主读数, 停止沿, 起始沿) → 中位 + MAD 判定;
//    成功 = 点头 + 只回写本输出模式的延迟 VAR (hid: HID_L_EST / pad: PAD_L_EST /
//    p5g: P5G_L_EST — 三套输出各一格, 互不覆盖), 失败 =
//    摇头 + 原因, 绝不写编造的值。速度一概不标 (手感走下面四个倍率)。
//
//  拉枪速度: 四个逐轴倍率 —— 腰射一对 (--spd), ADS 键 (右键) 按住期间一对
//    (--ads-spd); 有效灵敏度 = 基线/(倍率/100), 100 = 基线, 调大 = 更快。
//
//  本文件为程序入口: 参数解析, 设备打开, 线程孵化与 timerfd 控制主循环 (拍率 =
//    DEFAULT_FREQ, core/state.h); 其余按归属分模块 — core/ (共享状态/控制律/
//    估计器/标定/TRT 辅助), io/ (采集/鼠标输入与 USB 输出/热参)。
// ============================================================================

#include <algorithm>
#include <array>
#include <cerrno>
#include <cstdint>
#include <cstdlib>
#include <fstream>
#include <functional>
#include <iostream>
#include <stdexcept>
#include <string>
#include <thread>
#include <sstream>
#include <cmath>

#include <signal.h>
#include <sys/epoll.h>
#include <sys/timerfd.h>
#include <unistd.h>

#include "core/calib.h"
#include "core/auto_crouch.h"
#include "core/auto_flash.h"
#include "core/fire_burst.h"
#include "core/spray_body.h"
#include "core/control.h"
#include "core/recoil.h"
#include "io/direction_alert.h"
#include "core/state.h"
#include "io/calib_run.h"
#include "io/capture.h"
#include "io/hid_mouse.h"
#include "io/hotctl.h"
#include "io/pad_input.h"
#include "io/pad_output.h"
#include "io/pad_p5g.h"
#include "io/pad_xinput.h"
#include "io/usbraw.h"
#include "io/weapon_slots.h"

// ========================= 命令行交互 =========================
static std::string get_input_with_default(const std::string& prompt, const std::string& def) {
    std::cout << prompt << " [" << def << "]: ";
    std::string line; std::getline(std::cin, line);
    return line.empty() ? def : line;
}

// ========================= main =========================
static FireDecision auto_fire_tick(AutoFire& machine,const AutoFireConfig& config,uint16_t physical,int fps,bool hidg,bool ads_ready,
                                   bool* target_approaching=nullptr,float approach_px=0){
    if(target_approaching)*target_approaching=false;
    FireFrame f;
    const bool ads=(physical&RIGHT_KEY)!=0;
    const bool manual_fire=(physical&LEFT_KEY)!=0;
    f.continuous_hip=!ads&&g_hip_continuous.load();
    f.armed=hidg&&g_aim_enabled.load()&&(ads||f.continuous_hip)&&!(physical&BOTH_SIDE_KEYS)&&
            !g_calib_collect.load()&&!g_calib_request.load();
    const bool approach_armed=target_approaching&&approach_px>0&&hidg&&g_aim_enabled.load()&&
        (ads||(f.continuous_hip&&config.hip_enabled)||manual_fire)&&
        !(physical&SIDE_KEY)&&!g_calib_collect.load()&&!g_calib_request.load();
    f.period_ms=1000.0/std::max(1,fps);
    f.ads_ready=ads_ready;
    if((config.enabled&&f.armed&&ads_ready&&(!f.continuous_hip||config.hip_enabled))||approach_armed){
        float px,py,vx,vy,ax,ay,le,dt,alpha,beta;
        std::chrono::steady_clock::time_point tp;
        {std::lock_guard<std::mutex> lock(g_target.mtx);
         f.box=g_target.fire;f.epoch=g_target.epoch;
         f.velocity_trusted=f.box.velocity_trusted;
         f.valid=g_target.valid&&f.box.ballistic_selection==g_ballistic_selection.load()&&
             source_fresh(g_target.source,g_pc_source_epoch.load(),
             std::chrono::duration_cast<std::chrono::microseconds>(std::chrono::steady_clock::now().time_since_epoch()).count());
         f.period_ms=source_period(g_target.source,float(f.period_ms));
         const auto reference=g_recoil_reference.load();
         f.reference_x=reference.x/g_target.source.pixels_per_unit+f.box.reticle_x-(ads?f.box.tracking_lead:0);
         f.ballistic_ready=!ads||!f.box.ballistic_enabled||f.box.ballistic_distance_m>0;
         f.reference_y=reference.y/g_target.source.pixels_per_unit+f.box.reticle_y+(ads?f.box.ballistic_lift:0);
         px=g_target.px;py=g_target.py;vx=g_target.vx;vy=g_target.vy;
         ax=g_target.ax_e;ay=g_target.ay_e;le=g_target.l_est_ms;tp=g_target.t_pub;
         dt=g_target.last_dt;alpha=g_target.last_alpha;beta=g_target.last_beta;}
        f.age_ms=elapsed_ms(std::chrono::steady_clock::now(),tp);
        if(f.valid&&f.age_ms>=0&&f.age_ms<2*f.period_ms){
            float horizon=float(f.age_ms)+le*PRED_L_COMP;
            float ex=ax*dt*(alpha/std::max(beta,1e-9f)-.5f);
            float ey=ay*dt*(alpha/std::max(beta,1e-9f)-.5f);
            auto past=g_counts.at(shift_ms(tp,-double(le*PRED_L_COMP)));
            auto now=g_counts.cum();
            f.observed_shift_x=-s_hid_now(ads,0)*float(now.first-past.first);
            f.observed_shift_y=-s_hid_now(ads,1)*float(now.second-past.second);
            const float lookahead_x=bounded_lookahead(vx+ex,f.box.w,f.velocity_trusted);
            f.shift_x=px-f.box.aim_x+(vx+ex)*horizon+.5f*ax*horizon*horizon+lookahead_x-
                      s_hid_now(ads,0)*float(now.first-past.first);
            f.shift_y=py-f.box.aim_y+(vy+ey)*horizon+.5f*ay*horizon*horizon-
                      s_hid_now(ads,1)*float(now.second-past.second);
            if(approach_armed&&f.box.sequence&&f.ballistic_ready&&
               (f.box.enemy||(config.allow_ai&&f.box.ai))&&
               std::isfinite(f.box.confidence)&&f.box.confidence>=config.min_confidence&&
               std::isfinite(f.shift_x)&&std::isfinite(f.shift_y)&&
               std::isfinite(f.observed_shift_x)&&std::isfinite(f.observed_shift_y)){
                const float pred_d=std::hypot(f.box.aim_x+f.shift_x-f.reference_x,
                                              f.box.aim_y+f.shift_y-f.reference_y);
                const float obs_d=std::hypot(f.box.aim_x+f.observed_shift_x-f.reference_x,
                                             f.box.aim_y+f.observed_shift_y-f.reference_y);
                *target_approaching=std::min(pred_d,obs_d)<=approach_px;
            }
        }
    }
    auto result=machine.step(config,f);
    return result;
}
static void auto_fire_status(const AutoFireConfig& c,const FireDecision& d){
    static auto last=std::chrono::steady_clock::time_point::min();
    auto now=std::chrono::steady_clock::now();
    if(last!=std::chrono::steady_clock::time_point::min()&&elapsed_ms(now,last)<(c.enabled?1000:10000))return;
    last=now;
    std::ostringstream line;
    line<<"[AUTO_FIRE] {\"pid\":"<<getpid()<<",\"enabled\":"<<(c.enabled?"true":"false")
        <<",\"observe_only\":"<<(c.observe_only?"true":"false")<<",\"hip_enabled\":"<<(c.hip_enabled?"true":"false")
        <<",\"reason\":\""<<fire_reason(d.reason)
        <<"\",\"would_fire\":"<<(d.would_fire?"true":"false")<<",\"requested\":"<<(d.press?"true":"false")
        <<",\"accepted\":"<<(g_auto_fire_accepted.load()?"true":"false")
        <<",\"busy\":"<<(g_auto_fire_busy.load()?"true":"false")<<"}\n";
    std::cout<<line.str();
}
int main(int argc, char* argv[]) {
    std::cout<<"========================================\n"
             <<"  AI 视觉自瞄 (ff_pi_acc 控制律)\n"
             <<"========================================\n";

    std::string a_m,a_c,a_t,a_y,a_d,a_f,a_x,a_l,a_S,a_k,a_v,a_r,a_D;
    std::string a_o,a_a,a_e,a_spd,a_adsspd; bool have_e=false;
    std::string a_M,a_P,a_T; bool pad_dump=false, middle_hip_toggle=false;
    CaptureOptions capture;
    std::string direction_classes;
    int auto_flash_frames=2;
    AutoFireConfig auto_fire_config;
    bool secondary_auto_fire=false;
    AutoFire auto_fire_machine;
    int burst_interval_ms=0,burst_wait_ms=0;
    int burst_min_shots=1,burst_max_shots=3;
    bool auto_crouch_enabled=false;
    int auto_crouch_lead_ms=80,auto_crouch_approach_px=180,auto_crouch_hold_ms=0;
    int spray_body_shots=4;
    double spray_body_period_ms=100.0;
    std::string spray_body_classes,spray_head_classes;
    std::array<RecoilConfig,3> recoil_configs;
    std::array<int,3> sniper_ads_ms{-1,-1,-1};
    SniperAdsGate sniper_ads;
    bool primary_recoil_slot=false, secondary_recoil_slot=false;
    bool recoil_hip_fire=false;
    Recoil recoil_machine;
    std::string auto_fire_classes;
    std::string class_offsets,class_pixel_offsets,class_min_heights,target_min_heights,ads_classes;
    std::string hid_device="/dev/hidg0";
    int fire_ms=300; double auto_s=10;
    int cooldown_ms=500; int jpeg_q=95;

    for (int i=1;i<argc;++i) {
        std::string arg=argv[i];
        if      (arg=="-m"&&i+1<argc) a_m=argv[++i];
        else if (arg=="-c"&&i+1<argc) a_c=argv[++i];
        else if (arg=="-t"&&i+1<argc) a_t=argv[++i];
        else if (arg=="-y"&&i+1<argc) a_y=argv[++i];
        else if (arg=="-d"&&i+1<argc) a_d=argv[++i];
        else if (arg=="-f"&&i+1<argc) a_f=argv[++i];
        else if (arg=="-x"&&i+1<argc) a_x=argv[++i];
        else if (arg=="-l"&&i+1<argc) a_l=argv[++i];
        else if (arg=="-S"&&i+1<argc) a_S=argv[++i];
        else if (arg=="-k"&&i+1<argc) a_k=argv[++i];
        else if (arg=="-v"&&i+1<argc) a_v=argv[++i];
        else if (arg=="-o"&&i+1<argc) a_o=argv[++i];
        else if (arg=="-a"&&i+1<argc) a_a=argv[++i];
        else if (arg=="-e"&&i+1<argc) { a_e=argv[++i]; have_e=true; }
        else if (arg=="-F"&&i+1<argc) fire_ms=std::stoi(argv[++i]);
        else if (arg=="-A"&&i+1<argc) auto_s=std::stod(argv[++i]);
        else if (arg=="-C"&&i+1<argc) cooldown_ms=std::stoi(argv[++i]);
        else if (arg=="-q"&&i+1<argc) jpeg_q=std::stoi(argv[++i]);
        else if (arg=="-r"&&i+1<argc) a_r=argv[++i];
        else if (arg=="-D"&&i+1<argc) a_D=argv[++i];
        else if (arg=="-M"&&i+1<argc) a_M=argv[++i];
        else if (arg=="--recoil-hip-fire") recoil_hip_fire=true;
        else if ((arg=="--recoil-data"||arg=="--recoil-slot1"||arg=="--recoil-slot2")&&i+1<argc) {
            const int slot=arg=="--recoil-data"?0:arg.back()-'0';
            const std::string payload=argv[++i];
            if(slot==1)primary_recoil_slot=true;
            if(slot==2)secondary_recoil_slot=true;
            try {recoil_configs[slot]=slot&&payload=="off"?RecoilConfig{}:RecoilConfig::parse(payload);}
            catch(const std::exception& e){std::cerr<<e.what()<<"\n";return 1;}
        }
        else if ((arg=="--ballistics-slot0"||arg=="--ballistics-slot1"||arg=="--ballistics-slot2")&&i+1<argc){
            try {capture.ballistics[arg.back()-'0']=BallisticConfig::parse(argv[++i]);}
            catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}
        }
        else if (arg=="--ballistics-body-class"&&i+1<argc)capture.ballistic_body_class=std::stoi(argv[++i]);
        else if (arg=="--ballistics-head-class"&&i+1<argc)capture.ballistic_head_class=std::stoi(argv[++i]);
        else if ((arg=="--sniper-ads-slot0"||arg=="--sniper-ads-slot1"||arg=="--sniper-ads-slot2")&&i+1<argc){
            const std::string delay=argv[++i];size_t used=0;int value=-1;
            try {value=std::stoi(delay,&used);}
            catch(const std::exception&){return 1;}
            if(used!=delay.size()||value<0||value>2000)return 1;
            sniper_ads_ms[arg.back()-'0']=value;
        }
        else if (arg=="-P"&&i+1<argc) a_P=argv[++i];
        else if (arg=="-T"&&i+1<argc) a_T=argv[++i];
        else if (arg=="--pad-dump") pad_dump=true;
        else if (arg=="--capture-format"&&i+1<argc) capture.format=argv[++i];
        else if (arg=="--capture-source"&&i+1<argc){
            capture.source=argv[++i];if(capture.source!="camera"&&capture.source!="pc"&&capture.source!="obs")return 1;
        }
        else if (arg=="--obs-port"&&i+1<argc){capture.obs_port=std::stoi(argv[++i]);if(capture.obs_port<1024||capture.obs_port>65535)return 1;}
        else if (arg=="--obs-codec"&&i+1<argc){capture.obs_codec=argv[++i];if(capture.obs_codec!="h264"&&capture.obs_codec!="h265")return 1;}
        else if (arg=="--obs-bind"&&i+1<argc){capture.obs_bind=argv[++i];if(capture.obs_bind.empty())return 1;}
        else if (arg=="--obs-crop-size"&&i+1<argc){capture.obs_crop_size=std::stoi(argv[++i]);if(capture.obs_crop_size<64||capture.obs_crop_size>2160)return 1;}
        else if (arg=="--pc-port"&&i+1<argc){capture.pc_port=std::stoi(argv[++i]);if(capture.pc_port<1024||capture.pc_port>65535)return 1;}
        else if (arg=="--pc-game-code"&&i+1<argc){capture.pc_game_code=std::stoi(argv[++i]);if(capture.pc_game_code<1||capture.pc_game_code>4)return 1;}
        else if (arg=="--pc-crop-size"&&i+1<argc){capture.pc_crop_size=std::stoi(argv[++i]);if(capture.pc_crop_size!=416&&capture.pc_crop_size!=640&&capture.pc_crop_size!=932&&capture.pc_crop_size!=1280)return 1;}
        else if (arg=="--reticle-engine"&&i+2<argc){
            capture.reticle_engine=argv[++i];
            capture.reticle_threshold=std::stof(argv[++i]);
            if(!std::isfinite(capture.reticle_threshold)||capture.reticle_threshold<=0||capture.reticle_threshold>=1)return 1;
        }
        else if (arg=="--pc-max-age"&&i+1<argc){
            capture.pc_max_age_ms=std::stof(argv[++i]);
            if(!std::isfinite(capture.pc_max_age_ms)||capture.pc_max_age_ms<=0||capture.pc_max_age_ms>TARGET_STALE_MS)return 1;
        }
        else if (arg=="--pc-coordinate-scale"&&i+1<argc){
            capture.pc_coordinate_scale=std::stof(argv[++i]);
            if(!std::isfinite(capture.pc_coordinate_scale)||capture.pc_coordinate_scale<=0||capture.pc_coordinate_scale>4)return 1;
        }
        else if (arg=="--pc-desktop"&&i+1<argc){
            std::string size=argv[++i];size_t split=size.find('x');if(split==std::string::npos)return 1;
            capture.pc_desktop_width=std::stoi(size.substr(0,split));capture.pc_desktop_height=std::stoi(size.substr(split+1));
            if(capture.pc_desktop_width<640||capture.pc_desktop_height<640)return 1;
        }
        else if (arg=="--cuda-graph")capture.cuda_graph=true;
        else if (arg=="--preprocess"&&i+1<argc) capture.preprocess=argv[++i];
        else if (arg=="--output-format"&&i+1<argc) {
            capture.output_format=argv[++i];
            if(capture.output_format!="raw"&&capture.output_format!="end2end")return 1;
        }
        else if (arg=="--ads-classes"&&i+1<argc) ads_classes=argv[++i];
        else if (arg=="--video"&&i+1<argc) capture.video=argv[++i];
        else if (arg=="--target-offsets"&&i+1<argc) class_offsets=argv[++i];
        else if (arg=="--target-y-pixels"&&i+1<argc) class_pixel_offsets=argv[++i];
        else if (arg=="--target-y-min-height"&&i+1<argc) class_min_heights=argv[++i];
        else if (arg=="--target-min-height"&&i+1<argc) target_min_heights=argv[++i];
        else if (arg=="--expected-classes"&&i+1<argc) capture.expected_classes=std::stoi(argv[++i]);
        else if (arg=="--max-frames"&&i+1<argc) capture.max_frames=std::stoi(argv[++i]);
        else if (arg=="--hid-device"&&i+1<argc) hid_device=argv[++i];
        else if (arg=="--telemetry"&&i+1<argc) capture.telemetry=argv[++i];
        else if (arg=="--calib-profile"&&i+1<argc) capture.calib_profile=argv[++i];
        else if (arg=="--direction-alert"&&i+2<argc) {
            capture.direction_game=argv[++i];direction_classes=argv[++i];
        }
        else if (arg=="--mjpeg-roi") capture.mjpeg_roi=true;
        else if (arg=="--fast-association") capture.fast_association=true;
        else if (arg=="--head-gap-support"&&i+2<argc) {
            capture.support_head_class=std::stoi(argv[++i]);
            capture.support_body_class=std::stoi(argv[++i]);
        }
        else if (arg=="--tracking-lead"&&i+1<argc){
            try {capture.tracking_lead=TrackingLeadConfig::parse(argv[++i]);}
            catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}
        }
        else if (arg=="--aim-strength"&&i+1<argc) {
            std::string value=argv[++i];
            size_t used=0;int percent=0;
            try {percent=std::stoi(value,&used);} catch(const std::exception&) {return 1;}
            if(used!=value.size()||percent<0||percent>100)return 1;
            g_aim_output_scale.store(percent/100.f);
        }
        else if (arg=="--aim-output-limit") {
            if(i+1>=argc)return 1;
            const std::string value=argv[++i];
            size_t used=0;
            float limit=0;
            try {limit=std::stof(value,&used);} catch(const std::exception&) {return 1;}
            if(used!=value.size()||!std::isfinite(limit)||limit<100||limit>20000)return 1;
            g_aim_output_limit.store(limit/1000.0f);
        }
        else if (arg=="--middle-hip-toggle") middle_hip_toggle=true;
        else if (arg=="--human-motion") g_human_motion_enabled.store(true);
        else if (arg=="--spray-body"&&i+1<argc){
            std::istringstream in(argv[++i]);std::string extra;
            if(!(in>>spray_body_shots>>capture.spray_body_y_percent>>spray_body_period_ms)||in>>extra||
               spray_body_shots<1||spray_body_shots>100||
               !std::isfinite(capture.spray_body_y_percent)||capture.spray_body_y_percent<0||capture.spray_body_y_percent>100||
               !std::isfinite(spray_body_period_ms)||spray_body_period_ms<20.0||spray_body_period_ms>60000.0)return 1;
            capture.spray_body_enabled=true;
        }
        else if (arg=="--spray-body-classes"&&i+1<argc) spray_body_classes=argv[++i];
        else if (arg=="--spray-head-classes"&&i+1<argc) spray_head_classes=argv[++i];
        else if (arg=="--auto-fire") auto_fire_config.enabled=true;
        else if (arg=="--secondary-auto-fire") secondary_auto_fire=true;
        else if (arg=="--auto-fire-burst"&&i+1<argc){
            std::istringstream in(argv[++i]);std::string extra;
            if(!(in>>burst_interval_ms>>burst_wait_ms)||
               burst_interval_ms<1||burst_interval_ms>60000||burst_wait_ms<0||burst_wait_ms>5000)return 1;
            in>>std::ws;
            if(!in.eof()&&(!(in>>burst_min_shots>>burst_max_shots)||in>>extra||
                           burst_min_shots<1||burst_max_shots<burst_min_shots))return 1;
        }
        else if (arg=="--auto-fire-crouch"&&i+1<argc){
            std::istringstream in(argv[++i]);std::string extra;
            if(!(in>>auto_crouch_lead_ms)||auto_crouch_lead_ms<0||auto_crouch_lead_ms>500)return 1;
            in>>std::ws;
            if(!in.eof()){
                if(!(in>>auto_crouch_approach_px)||auto_crouch_approach_px<1||auto_crouch_approach_px>2000)return 1;
                in>>std::ws;
                if(!in.eof()&&(!(in>>auto_crouch_hold_ms)||in>>extra||auto_crouch_hold_ms<0||auto_crouch_hold_ms>2000))return 1;
            }
            auto_crouch_enabled=true;
        }
        else if ((arg=="--auto-flash-height"||arg=="--auto-flash-frames")&&i+1<argc){
            const bool height=arg=="--auto-flash-height";
            const std::string option=argv[++i];size_t used=0;int value=0;
            try {value=std::stoi(option,&used);}
            catch(const std::exception&) {return 1;}
            if(used!=option.size()||value<1||value>(height?2160:10))return 1;
            if(height)capture.auto_flash_height=value;
            else auto_flash_frames=value;
        }
        else if (arg=="--auto-fire-no-hip") auto_fire_config.hip_enabled=false;
        else if (arg=="--auto-fire-allow-ai") auto_fire_config.allow_ai=true;
        else if (arg=="--auto-fire-mode"&&i+1<argc){
            std::string mode=argv[++i];if(mode!="observe"&&mode!="live")return 1;
            auto_fire_config.observe_only=mode=="observe";
        }
        else if (arg=="--auto-fire-confidence"&&i+1<argc)auto_fire_config.min_confidence=std::stof(argv[++i]);
        else if (arg=="--auto-fire-inset"&&i+1<argc)auto_fire_config.inset=std::stof(argv[++i]);
        else if (arg=="--auto-fire-body-scale"&&i+1<argc)auto_fire_config.body_scale=std::stof(argv[++i]);
        else if (arg=="--auto-fire-frames"&&i+1<argc)auto_fire_config.confirm_frames=std::stoi(argv[++i]);
        else if (arg=="--auto-fire-classes"&&i+1<argc)auto_fire_classes=argv[++i];
        else if (arg=="--cs2-factions"&&i+1<argc){
            if(!capture.cs2_factions.parse(argv[++i]))return 1;
        }
        else if (arg=="--auto-fire-ai-class"&&i+1<argc)capture.auto_fire_ai_class=std::stoi(argv[++i]);
        else if (arg=="--auto-fire-body-class"&&i+1<argc)capture.auto_fire_body_class=std::stoi(argv[++i]);
        else if (arg=="--capture-size"&&i+1<argc) {
            std::string size=argv[++i];size_t split=size.find('x');
            if(split==std::string::npos)return 1;
            capture.source_width=std::stoi(size.substr(0,split));
            capture.source_height=std::stoi(size.substr(split+1));
            if(capture.source_width<=0||capture.source_height<=0)return 1;
        }
        else if (arg=="--spd"&&i+1<argc) a_spd=argv[++i];
        else if (const auto* scale=arg.rfind("--",0)==0?find_control_scale(std::string_view(arg).substr(2)):nullptr) {
            if(i+1>=argc||!scale->set(argv[++i])){
                std::cerr<<arg<<" requires a scale in "<<(scale->positive?"(0,":"[0,")<<CONTROL_SCALE_MAX<<"]\n";
                return 1;
            }
        }
        else if (arg=="--ads-spd"&&i+1<argc) a_adsspd=argv[++i];
        else if (arg=="-h"||arg=="--help") {
            std::cout<<"Nano: -M sim|hidg|hid|pad|p5g; -c <ordered class IDs>\n"
                "  --response (0,3] bandwidth scale; --i-cap [0,3] integral output cap scale\n"
                "  --ff-scale [0,3] velocity feedforward scale\n"
                "  --p-scale --i-scale --d-scale [0,3] independent gains (defaults 1,1,0)\n"
                "  --capture-format NV12|MJPG|YUY2 --preprocess crop|letterbox\n"
                "  --capture-source camera|pc --pc-port <port> --pc-desktop <WxH>\n"
                "  --pc-game-code [1,4] --pc-max-age <ms> --pc-coordinate-scale <native/reference>\n"
                "  --pc-crop-size 416|640|932|1280 (matched to the model input)\n"
                "  --cuda-graph captures fixed-device preprocess/inference/output operations\n"
                "  --recoil-data <NRC1 through NRC5 timed curve> supports HIDG or SIM observe mode\n"
                "  --recoil-hip-fire allows manual hip-fire recoil compensation while continuous hip tracking is on\n"
                "  --recoil-slot1 <curve|off> optional primary weapon in HIDG\n"
                "  --recoil-slot2 <curve|off> activate second weapon for 20 seconds with Mouse5 in HIDG\n"
                "  --secondary-auto-fire enable automatic fire while the temporary second slot is active\n"
                "  --ballistics-slot0/1/2 <speed zero distance body_px vfov scale> ADS holdover in HIDG\n"
                "  --tracking-lead <body_ms head_ms max_ms body_class head_class [other_body other_head]> size-based ADS lead\n"
                "  --cs2-factions <ct_head ct_body t_head t_body> switch targets with mouse button 5 in HIDG\n"
                "  --ballistics-body-class <id> --ballistics-head-class <id> select enemy boxes\n"
                "  --sniper-ads-slot0/1/2 [0,2000] milliseconds before scoped auto fire\n"
                "  --mjpeg-roi decodes only the unscaled MJPEG center ROI when full frames are unnecessary\n"
                "  --target-offsets <percent,...> --expected-classes <count>\n"
                "  --output-format raw|end2end --ads-classes <additional-class,...>\n"
                "  --hip-response (0,3] --hip-i-cap [0,3] --hip-ff-scale [0,3]\n"
                "  --hip-p-scale --hip-i-scale --hip-d-scale [0,3] hip overrides\n"
                "  --target-y-pixels <pixels,...> per-class source-pixel shift, positive downward\n"
                "  --target-y-min-height <pixels,...> zero shift below threshold, full at twice threshold\n"
                "  --target-min-height <pixels,...> minimum source box height per -c class, 0 disables\n"
                "  --video <file> (sim only) --max-frames <count> --hid-device /dev/hidg0\n"
                "  --reticle-engine <path> <confidence> detects the reticle in a 128x128 center crop\n"
                "  --telemetry <prefix> writes local detection JSONL and motion CSV\n"
                "  --direction-alert <game> <head/body IDs> publishes screen direction cues\n"
                "  --fast-association enables corroborated same-class motion recovery\n"
                "  --head-gap-support <head ID> <body ID> allows one corroborated ADS prediction frame\n"
                "  --aim-strength <0..100> scales aim corrections on both axes (default 100)\n"
                "  --aim-output-limit <100..20000> final per-axis aim speed in px/s (defaults to -x)\n"
                "  --middle-hip-toggle toggles hands-free hip tracking (HIDG, uses --auto-fire-classes)\n"
                "  --auto-fire --auto-fire-mode observe|live (HIDG, ADS or continuous hip tracking)\n"
                "  --auto-flash-height [1,2160] press Mouse4 on a visible enemy (HIDG, native px, uses --auto-fire-classes)\n"
                "  --auto-flash-frames [1,10] consecutive detections, default 2\n"
                "  --auto-fire-no-hip disables firing from continuous hip tracking\n"
                "  --auto-fire-confidence [0,1] --auto-fire-frames [1,10]\n"
                "  --auto-fire-burst <interval_ms recovery_ms [min_shots max_shots]> random click bursts\n"
                "  --auto-fire-classes <enemy IDs> --auto-fire-ai-class <ID> --auto-fire-allow-ai\n"
                "  --auto-fire-inset <-1..0.45> --auto-fire-body-scale <0.1..4> --auto-fire-body-class <ID>\n"
                "  --capture-size <width>x<height> matches the actual capture stream\n"
                "用法: "<<argv[0]<<" [自瞄选项] [采集选项]\n"
                "\n自瞄选项:\n"
                "  -m <路径>  模型       -c <ID>   类别      -t <阈值> 置信度\n"
                "  -y <偏移>  部位       -d <采集卡> 名字或 /dev/videoN\n"
                "  -f <帧率>  120/60     -x <速度> 最大px/s\n"
                "  -l <L>     初始延迟\n"
                "  -S <脚本>  回写路径 (标定只写本输出模式的延迟 VAR:\n"
                "             hid → HID_L_EST, pad → PAD_L_EST, p5g → P5G_L_EST)\n"
                "  -k <键>   fire/ads/both/any (any includes middle)  -v <y/n> 预览\n"
                "  --spd <x>[,<y>]      拉枪速度倍率逐轴 (默认 100 = 基线; 调大=更快; 热参 spdx/spdy)\n"
                "  --ads-spd <x>[,<y>]  ADS 键按住时的同一对 (默认 100; 热参 adsspdx/adsspdy)\n"
                "  -r <半径>  FOV 半径 px (默认 150, 10–2000)\n"
                "  -a <y/n>   鼠标接管 (默认 y; n=纯透传: 不注入, 检测/采集照常)\n"
                "\n输出模式 (互斥, 缺省 hid):\n"
                "  -M <模式>  hid=USB raw_gadget 鼠标 (游戏内鼠标灵敏度生效)\n"
                "             pad=XInput 手柄输出: 物理手柄全透传 + 控制律注入右摇杆,\n"
                "                 以 raw_gadget 呈现微软有线 360 手柄 (0x045E/0x028E) 给宿主\n"
                "             p5g=PS5 手柄输出: 同一输入/合并/标定链, 对 PS5 呈现 P5 General\n"
                "                 加密狗 (0x2B81/0x0101), 真加密狗插本机 USB 口作签名协处理器\n"
                "                 (每份报告经它签名后才上线; 缺席时不产生任何报告)\n"
                "  -P <子串>  手柄 /dev/input/by-id 匹配子串 (默认空 = 任一 *-event-joystick\n"
                "             节点; P5 General 加密狗自身的节点已被排除)\n"
                "  -T <百分比> 手柄触发阈值 (默认 6 = 该手柄扳机实测 flat 15/255; RT/LT\n"
                "             两键共享; 只作用于触发判定, 扳机模拟量仍 1:1 透传; 热参 padthr)\n"
                "  --pad-dump 叠加调试输出: ≥50ms 打印合并后逻辑态 (透传/注入验证)\n"
                "             标定期打印的就是激励波形 (右摇杆按计划偏转, 人手通道归中)\n"
                "\n鼠标输入选项 (hid 模式):\n"
                "  -D <子串>  鼠标 /dev/input/by-id 匹配子串 (默认空 = 任一 *-event-mouse\n"
                "             字典序首个; 手柄插着时建议指定, 否则可能选中其附属鼠标接口)\n"
                "\n采集选项 (不传 -o 则纯自瞄不截图):\n"
                "  -o <目录>  输出目录 (自动建 fire/ det/ auto/ 子目录)\n"
                "  -e <列表>  启用的截图源 fire/det/auto 逗号分隔 (默认全部; 也可运行中热切)\n"
                "  -F <ms>    开火截图间隔 (默认 300)\n"
                "  -A <秒>    定时截图间隔 (默认 10, 随机 0.5x~1.5x)\n"
                "  -C <ms>    检测/定时截图冷却 (默认 500, 开火不受限)\n"
                "  -q <1-100> JPEG 质量 (默认 95)\n";
            return 0;
        }
    }

    std::string model_path;
    if (!a_m.empty()) { model_path=a_m;
        if (!std::ifstream(model_path).good()) { std::cerr<<"❌ 模型不存在\n"; return 1; }
    } else { while(true) { std::cout<<"模型路径: "; std::getline(std::cin,model_path);
             if (std::ifstream(model_path).good()) break; std::cerr<<"文件不存在\n"; } }

    std::istringstream class_stream(!a_c.empty()?a_c:get_input_with_default("类别ID","0"));
    std::string class_item;
    while (std::getline(class_stream,class_item,',')) {
        size_t used=0; int value=std::stoi(class_item,&used);
        if (used!=class_item.size()||value<0) return 1;
        capture.classes.push_back(value);
    }
    if (capture.classes.empty()) return 1;
    int cls=capture.classes.front();
    // 交互默认与启动模板/文档同值 (置信度 0.5; 速度上限 2000 = scripts/game/
    //   template.sh.example 里 MAX_SPEED 的成文推导的落点) — 只交互式跑固件的人与经
    //   webui/模板启动的人落在同一个工作点上。
    float conf    =std::stof(!a_t.empty()?a_t:get_input_with_default("置信度","0.5"));
    if(!std::isfinite(auto_fire_config.min_confidence)||auto_fire_config.min_confidence<0||auto_fire_config.min_confidence>1||
       !std::isfinite(auto_fire_config.inset)||auto_fire_config.inset< -1||auto_fire_config.inset>.45f||
       !std::isfinite(auto_fire_config.body_scale)||auto_fire_config.body_scale<.1f||auto_fire_config.body_scale>4||
       auto_fire_config.confirm_frames<1||auto_fire_config.confirm_frames>10||capture.auto_fire_ai_class< -1||capture.auto_fire_body_class< -1)return 1;
    if(!auto_fire_classes.empty()){
        std::istringstream ids(auto_fire_classes);std::string item;
        while(std::getline(ids,item,',')){
            size_t used=0;int value=std::stoi(item,&used);
            if(used!=item.size()||value<0||(capture.expected_classes&&value>=capture.expected_classes))return 1;
            capture.auto_fire_classes.push_back(value);
        }
    }
    if(!spray_body_classes.empty()){
        std::istringstream ids(spray_body_classes);std::string item;
        while(std::getline(ids,item,',')){
            size_t used=0;int value=std::stoi(item,&used);
            if(used!=item.size()||value<0||(capture.expected_classes&&value>=capture.expected_classes))return 1;
            capture.spray_body_classes.push_back(value);
        }
    }
    if(!spray_head_classes.empty()){
        std::istringstream ids(spray_head_classes);std::string item;
        while(std::getline(ids,item,',')){
            size_t used=0;int value=std::stoi(item,&used);
            if(used!=item.size()||value<0||(capture.expected_classes&&value>=capture.expected_classes))return 1;
            capture.spray_head_classes.push_back(value);
        }
    }
    if(capture.spray_body_enabled&&capture.spray_body_classes.empty())return 1;
    if(capture.expected_classes&&capture.auto_fire_ai_class>=capture.expected_classes)return 1;
    if(capture.expected_classes&&capture.auto_fire_body_class>=capture.expected_classes)return 1;
    if(!capture.direction_game.empty()){
        const auto& game=capture.direction_game;
        if(game!="delta-force"&&game!="apex"&&game!="valorant"&&game!="cs2")return 1;
        std::istringstream ids(direction_classes);std::string item;
        while(std::getline(ids,item,',')){
            size_t used=0;int value=std::stoi(item,&used);
            if(used!=item.size()||value<0||(capture.expected_classes&&value>=capture.expected_classes))return 1;
            capture.direction_classes.push_back(value);
        }
        if(capture.direction_classes.empty())return 1;
    }
    float y_off   =std::stof(!a_y.empty()?a_y:get_input_with_default("Y偏移","65"));
    if(!ads_classes.empty()){
        std::istringstream ids(ads_classes);std::string item;
        while(std::getline(ids,item,',')){
            size_t used=0;int value=std::stoi(item,&used);
            if(used!=item.size()||value<0)return 1;
            capture.ads_classes.push_back(value);
        }
    }
    if (!class_offsets.empty()) {
        std::istringstream offsets(class_offsets);
        while (std::getline(offsets,class_item,',')) {
            size_t used=0; float value=std::stof(class_item,&used);
            if (used!=class_item.size()||!std::isfinite(value)||value<0||value>100) return 1;
            capture.offsets.push_back(value);
        }
        if (capture.offsets.size()!=capture.classes.size()) return 1;
    }
    if (!class_pixel_offsets.empty()) {
        std::istringstream pixels(class_pixel_offsets);
        try {
            while(std::getline(pixels,class_item,',')) {
                size_t used=0;float value=std::stof(class_item,&used);
                if(used!=class_item.size()||!std::isfinite(value)||std::fabs(value)>capture.source_height)return 1;
                capture.offset_pixels.push_back(value);
            }
        } catch(const std::exception&) { return 1; }
        if(capture.offset_pixels.size()!=capture.classes.size())return 1;
    }
    if (!class_min_heights.empty()) {
        std::istringstream heights(class_min_heights);
        try {
            while(std::getline(heights,class_item,',')) {
                size_t used=0;float value=std::stof(class_item,&used);
                if(used!=class_item.size()||!std::isfinite(value)||value<0||value>capture.source_height)return 1;
                capture.offset_min_heights.push_back(value);
            }
        } catch(const std::exception&) { return 1; }
        if(capture.offset_min_heights.size()!=capture.classes.size())return 1;
    }
    if (!target_min_heights.empty()) {
        std::istringstream heights(target_min_heights);
        try {
            while (std::getline(heights,class_item,',')) {
                size_t used=0;
                int value=std::stoi(class_item,&used);
                if (used!=class_item.size()||value<0||value>2160)return 1;
                capture.target_min_heights.push_back(value);
            }
        } catch (const std::exception&) { return 1; }
        if (target_min_heights.back()==','||capture.target_min_heights.size()!=capture.classes.size())return 1;
    }
    if ((capture.format!="NV12"&&capture.format!="MJPG"&&capture.format!="YUY2")||
        (capture.preprocess!="crop"&&capture.preprocess!="letterbox")||capture.max_frames<0) {
        std::cerr<<"Invalid capture options\n"; return 1;
    }
    int   cam_fps =std::stoi(!a_f.empty()?a_f:get_input_with_default("帧率","120"));
    cam_fps=std::clamp(cam_fps,1,240);
    float max_spd =std::stof(!a_x.empty()?a_x:get_input_with_default("最大速度","2000"));
    max_spd=std::clamp(max_spd,100.0f,20000.0f);
    const float max_v=max_spd/1000.0f;
    float init_l=std::clamp(std::stof(a_l.empty()?"60":a_l),L_MIN,L_MAX);
    const std::string persist_path=a_S;
    // 拉枪速度倍率 (核心语义见 core/state.h): 有效灵敏度 = 基线/(倍率/100),
    //   --spd <x>[,<y>] (y 省略 = 与 x 同) / --ads-spd <x>[,<y>]; 缺省 = 100 = 基线。
    //   整数步进; 越界按防误输入夹取到 [SPD_MIN, SPD_MAX] (有意义的带是 5..2000)。
    auto parse_spd=[&](const std::string& spec,int& x,int& y,const char* flag)->bool {
        if (spec.empty()) return true;
        auto val=[&](const std::string& t)->int {
            size_t p=0; int v=0;
            try { v=std::stoi(t,&p); } catch (const std::exception&) { p=0; }
            if (p!=t.size()) throw std::invalid_argument(flag);
            return spd_clamp(v); };
        size_t comma=spec.find(',');
        try { x=val(spec.substr(0,comma));
              y=(comma==std::string::npos)?x:val(spec.substr(comma+1)); }
        catch (const std::exception&) {
            std::cerr<<"❌ "<<flag<<" 须为 <x>[,<y>] 整数\n"; return false; }
        return true;
    };
    int spd_x=SPD_BASE,spd_y=SPD_BASE,ads_spd_x=SPD_BASE,ads_spd_y=SPD_BASE;
    if (!parse_spd(a_spd,spd_x,spd_y,"--spd")) return 1;
    if (!parse_spd(a_adsspd,ads_spd_x,ads_spd_y,"--ads-spd")) return 1;

    // 输出模式: hid (USB raw_gadget 鼠标) / pad (XInput 手柄输出) / p5g (PS5 手柄
    //   输出) — 互斥, 缺省 hid。三者的参数展开一致 (pad 与 p5g 只换输出后端,
    //   输入/合并/标定链与逐轴 spd 倍率完全共用), 各自独占 UDC 的 raw_gadget 会话。
    const std::string out_mode=a_M.empty()?"hid":a_M;
    if (out_mode!="hid"&&out_mode!="pad"&&out_mode!="p5g"&&out_mode!="sim"&&out_mode!="hidg") {
        std::cerr<<"❌ 未知模式 \""<<out_mode<<"\" (用 hid / pad / p5g)\n"; return 1;
    }
    const bool p5g_mode=(out_mode=="p5g");
    const bool pad_mode=(out_mode=="pad"||out_mode=="p5g");
    const bool sim_mode=(out_mode=="sim"), gadget_mode=(out_mode=="hidg");
    const bool cs2_faction_enabled=capture.cs2_factions.enabled();
    if(cs2_faction_enabled&&(!gadget_mode||
       (capture.expected_classes&&!capture.cs2_factions.fits(capture.expected_classes))||
       (!capture.cs2_factions.accepts(cls,false)&&!capture.cs2_factions.accepts(cls,true)))){
        std::cerr<<"CS2 faction switching requires HIDG and valid faction class IDs\n";return 1;
    }
    const bool has_ballistics=std::any_of(capture.ballistics.begin(),capture.ballistics.end(),
                                         [](const BallisticConfig& config){return config.enabled();});
    if(has_ballistics&&(!gadget_mode||capture.ballistic_body_class<0||
       (capture.expected_classes&&(capture.ballistic_body_class>=capture.expected_classes||
                                    capture.ballistic_head_class>=capture.expected_classes)))){
        std::cerr<<"Ballistics requires HIDG and valid enemy class IDs\n";return 1;
    }
    if(capture.auto_flash_height&&(!gadget_mode||capture.auto_fire_classes.empty())){
        std::cerr<<"--auto-flash-height requires HIDG and enemy class IDs\n";return 1;
    }
    if(middle_hip_toggle&&(!gadget_mode||capture.auto_fire_classes.empty())){
        std::cerr<<"--middle-hip-toggle requires HIDG and enemy class IDs\n";return 1;
    }
    if(((primary_recoil_slot||secondary_recoil_slot)&&!gadget_mode)||
       (recoil_configs[0].enabled&&!gadget_mode&&!(sim_mode&&recoil_configs[0].observe_only))){
        std::cerr<<"Recoil requires HIDG; SIM supports observe mode only\n";return 1;
    }
    // Bench-marked desktop/replay packets are admitted only without real I/O.
    if(sim_mode&&capture.source=="pc")capture.pc_game_code=0;
    if(auto_fire_config.enabled&&!gadget_mode&&!(sim_mode&&auto_fire_config.observe_only)){
        std::cerr<<"Auto fire live output requires HIDG; SIM supports observe mode only\n";return 1;
    }
    if(secondary_auto_fire&&(!gadget_mode||!secondary_recoil_slot)){
        std::cerr<<"--secondary-auto-fire requires a HIDG second weapon slot\n";return 1;
    }
    capture.diagnostics=sim_mode;
    if (!capture.video.empty()&&!sim_mode) {
        std::cerr<<"Video files require -M sim\n"; return 1;
    }
    // 标定回写的延迟 VAR: 三套输出各一格 (各脚本里各占一行), 按本次输出模式三选一。
    //   激励计划仍只有两套 (hid 一套, pad 与 p5g 共用), 变的是值落在哪个槽里。
    const char* cal_var = p5g_mode ? CAL_VAR_P5G : (pad_mode ? CAL_VAR_PAD : CAL_VAR_HID);
    if (!a_P.empty()&&!pad_mode) std::cout<<"⚠ 忽略 -P (仅手柄模式: 手柄选择)\n";
    if (!a_T.empty()&&!pad_mode) std::cout<<"⚠ 忽略 -T (仅手柄模式: 扳机触发阈值)\n";
    if (pad_dump&&!pad_mode) std::cout<<"⚠ 忽略 --pad-dump (仅手柄模式)\n";
    if (!a_D.empty()&&pad_mode) std::cout<<"⚠ 忽略 -D (仅 hid 模式: 鼠标选择)\n";
    const std::string pad_kw=a_P.empty()?DEFAULT_PAD_KEYWORD:a_P;
    // pad 触发阈值 (% 满量程): -T 或设计缺省 (出处见 io/pad_output.h) — 两键共享,
    //   热参 padthr 运行中可调, 只影响触发判定 (扳机模拟量不受影响)
    float pad_trig_thr=PAD_TRIG_THR_PCT;
    if (!a_T.empty()) {
        try { pad_trig_thr=std::stof(a_T); }
        catch (const std::exception&) { std::cerr<<"❌ -T 需为 <百分比>\n"; return 1; }
        pad_trig_thr=std::clamp(pad_trig_thr,0.0f,100.0f);
    }
    std::string aim_key=!a_k.empty()?a_k:get_input_with_default("触发键","fire");
    int aim_mode=0;
    if(aim_key=="ads")aim_mode=1; else if(aim_key=="both")aim_mode=2;
    else if(aim_key=="any")aim_mode=3;
    else if(aim_key!="fire")std::cerr<<"未知触发键, 用 fire\n";
    std::string pv=!a_v.empty()?a_v:get_input_with_default("预览(y/n)","n");
    bool preview=(pv=="y"||pv=="Y");
    if(!preview) unsetenv("DISPLAY");
    jpeg_q=std::clamp(jpeg_q,1,100);
    float fov_r=std::clamp(a_r.empty()?FOV_RADIUS:std::stof(a_r),FOV_RADIUS_MIN,FOV_RADIUS_MAX);

    // 鼠标接管 (默认开) 与截图源 (默认全开; -e 给出时以该列表为准, 可为空 = 全关)
    bool aim_on=!(a_a=="n"||a_a=="N");
    bool fire_on=true, det_on=true, auto_on=true;
    if (have_e) {
        fire_on=det_on=auto_on=false;
        std::string e=a_e;
        e.erase(std::remove(e.begin(),e.end(),' '),e.end());
        for (size_t p=0; p<e.size(); ) {
            size_t q=e.find(',',p); if (q==std::string::npos) q=e.size();
            std::string tok=e.substr(p,q-p);
            if      (tok=="fire") fire_on=true;
            else if (tok=="det")  det_on=true;
            else if (tok=="auto") auto_on=true;
            else std::cerr<<"未知截图源 \""<<tok<<"\" (可用: fire det auto)\n";
            p=q+1;
        }
    }

    // 热参数原子初始化 = CLI 值 (未收热参时运行行为与不给热参完全一致)
    g_conf_thr.store(conf); g_y_off_pct.store(y_off); g_max_v.store(max_v);
    g_aim_mode.store(aim_mode); g_fov_radius.store(fov_r);
    g_aim_enabled.store(aim_on);
    g_cap_fire.store(fire_on); g_cap_det.store(det_on); g_cap_auto.store(auto_on);
    g_spd_x.store(spd_x); g_spd_y.store(spd_y);
    g_ads_spd_x.store(ads_spd_x); g_ads_spd_y.store(ads_spd_y);
    g_pad_trig_thr.store(pad_trig_thr);

    const bool do_collect=!a_o.empty();
    if (do_collect) { ensure_dir(a_o); ensure_dir(a_o+"/fire");
                      ensure_dir(a_o+"/det"); ensure_dir(a_o+"/auto"); }

    std::string cam_dev;
    if (capture.source=="camera") {
        cam_dev=capture.video.empty()?resolve_cam_device(a_d.empty()?"/dev/video0":a_d):capture.video;
        if (cam_dev.empty()) return 1;
        if (access(cam_dev.c_str(),F_OK)!=0) {
            std::cerr<<"❌ 采集卡设备不存在: "<<cam_dev<<"\n"; return 1; }
        std::cout<<"✅ 采集卡: "<<cam_dev<<"\n";
    } else {
        std::cout<<"✅ 采集源: PC 原生画面\n";
    }

    std::ofstream motion;
    if (!capture.telemetry.empty()) {
        motion.open(capture.telemetry+".motion.csv");
        if (!motion) { std::cerr<<"Cannot open telemetry motion file\n";return 1; }
        motion<<"steady_us,input_dx,input_dy,requested_dx,requested_dy,buttons,accepted_total_x,accepted_total_y,aim_enabled\n";
    }
    auto motion_time=std::chrono::steady_clock::now();
    long long motion_ix=0,motion_iy=0,motion_ox=0,motion_oy=0;
    MouseState state;
    UsbRawSession usb;
    PadState padst;
    // 三模式单次运行只居其一, 且各自独占 UDC: hid = USB raw_gadget 鼠标,
    //   pad = XInput 有线手柄 (0x045E/0x028E), p5g = P5G 加密狗形态 HID 手柄
    //   (0x2B81/0x0101; 真加密狗经 hidraw 作签名协处理器, 缺席不阻塞启动)
    if      (p5g_mode) { if (!pad_p5g_start())   return 1; }
    else if (pad_mode) { if (!pad_xinput_start()) return 1; }
    else if (gadget_mode) {
        if (!hid_gadget_start(state,a_D,hid_device)) return 1;
        if(capture.auto_flash_height&&!hid_gadget_has_side_buttons()){
            std::cerr<<"[AUTO_FLASH] Disabled: Mouse4 requires a five-button HID descriptor\n";
            capture.auto_flash_height=0;
        }
        if(auto_crouch_enabled&&!hid_gadget_has_side_buttons()){
            std::cerr<<"[AUTO_CROUCH] Disabled: Mouse4 requires a five-button HID descriptor\n";
            auto_crouch_enabled=false;
        }
    }
    else if (!sim_mode) { if (!hid_mouse_start(state,usb,a_D)) return 1; }

    signal(SIGINT,signal_handler); signal(SIGTERM,signal_handler);
    { std::lock_guard<std::mutex> lk(g_target.mtx); g_target.l_est_ms=init_l; }
    // 自身运动账本的来源与账本→像素比例随输出模式 (io/pad_output.h; 单次运行一模式)
    own_motion_ledger_set(pad_mode);

    // 启动行: 模式名 + 本模式那一组参数 (延迟 4 个 spd) + 延迟落在哪条 VAR 上 ——
    //   现场第一眼要看清"现在用的是哪个槽"
    std::cout<<"初始: 模式="<<out_mode<<" L="<<init_l<<" ("<<cal_var<<")"
             <<" spd_x="<<spd_x<<" spd_y="<<spd_y
             <<" ads_spd_x="<<ads_spd_x<<" ads_spd_y="<<ads_spd_y<<" fov="<<fov_r<<"\n";
    if (p5g_mode)
        std::cout<<"模式: p5g (对 PS5 呈现 P5 General 手柄 0x2B81/0x0101, 真加密狗"
                    "经 hidraw 签名; 物理手柄全透传"
                 <<(pad_dump?", --pad-dump 叠加打印":"")<<")  触发阈值="<<pad_trig_thr<<"%\n";
    else if (pad_mode)
        std::cout<<"模式: pad (XInput 手柄 0x045E/0x028E 呈现给宿主, 物理手柄全透传"
                 <<(pad_dump?", --pad-dump 叠加打印":"")<<")  触发阈值="<<pad_trig_thr<<"%\n";
    else if (sim_mode||gadget_mode)
        std::cout<<"模式: "<<out_mode<<(sim_mode?" (no USB output)":" (existing composite HID)")<<"\n";
    else
        std::cout<<"模式: hid (USB raw_gadget 通用鼠标, 物理鼠标经 EVIOCGRAB 独占读取"
                    "并合并注入)\n";
    std::cout<<(pad_mode?"辅助瞄准注入: ":"鼠标接管: ")
             <<(aim_on?"开":"关 (纯透传: 原样透传, 检测/采集照常)")<<"\n";
    if (do_collect) {
        std::string srcs;
        auto add_src=[&](bool on,const char* n){ if(on){ if(!srcs.empty()) srcs+=","; srcs+=n; } };
        add_src(fire_on,"fire"); add_src(det_on,"det"); add_src(auto_on,"auto");
        std::cout<<"采集: "<<a_o<<"  源="<<(srcs.empty()?"(无)":srcs)
                 <<"  开火="<<fire_ms<<"ms  定时="<<auto_s<<"s  冷却="<<cooldown_ms<<"ms\n";
    } else
        std::cout<<"采集: 关闭 (未传 -o)\n";

    std::thread pad_reader;
    if (pad_mode) {
        // 启动一次性诊断: 手柄在位/节点提示 + -P 多匹配报错 (verbose); 读取线程
        //   自带缺席重试与掉线自愈, 未在位不阻塞启动
        std::string pd=find_pad_device(pad_kw,true);
        if (pd.empty()) std::cout<<"⚠ 手柄当前不在位 (读取线程每秒重试)\n";
        else            std::cout<<"✅ 手柄节点: "<<pd<<"\n";
        pad_reader=std::thread(pad_reader_thread,pad_kw,std::ref(padst));
    }

    std::thread writer; if (do_collect) writer=std::thread(writer_thread,jpeg_q);
    std::thread hot(hotctl_thread);
    WeaponSlotSelection weapon_slot(primary_recoil_slot?1:0);
    g_ballistic_selection.store(weapon_slot.active());
    Cs2FactionButton faction_button;
    if(cs2_faction_enabled){
        g_cs2_faction.store(capture.cs2_factions.accepts(cls,true));
        std::cout<<"[CS2_FACTION] "<<(g_cs2_faction.load()&1?"T":"CT")<<std::endl;
    }
    std::thread ai(ai_thread,model_path,cls,cam_dev,cam_fps,preview,
                   init_l,persist_path,cal_var,
                   pad_mode?CAL_MODE_PAD:CAL_MODE_HID,
                   a_o,fire_ms,auto_s,cooldown_ms,jpeg_q,capture);

    int tfd=timerfd_create(CLOCK_MONOTONIC,0);
    struct itimerspec its{}; its.it_value.tv_nsec=1;
    its.it_interval.tv_nsec=1'000'000'000/DEFAULT_FREQ;
    timerfd_settime(tfd,0,&its,nullptr);
    int ep=epoll_create1(0);
    struct epoll_event evt{}; evt.events=EPOLLIN; evt.data.fd=tfd;
    epoll_ctl(ep,EPOLL_CTL_ADD,tfd,&evt);

    std::cout<<"✅ "<<DEFAULT_FREQ<<"Hz 运行中, Ctrl+C 停止\n";
    if(middle_hip_toggle)std::cout<<"[HIP_TRACK] off (middle button toggle available)\n";
    const std::string hip_game=gadget_mode&&capture.direction_game=="delta-force"?capture.direction_game:"";
    DirectionAlert hip_status(hip_game);
    AutoFlash auto_flash;
    PreFireCrouch auto_crouch;
    FireBurst fire_burst;
    SprayBodyMode spray_body_mode;
    if(capture.auto_flash_height)std::cout<<"[AUTO_FLASH] Mouse4 threshold "<<capture.auto_flash_height
        <<" native px, confirm "<<auto_flash_frames<<" frames\n";
    if(auto_crouch_enabled)std::cout<<"[AUTO_CROUCH] Mouse4 lead "<<auto_crouch_lead_ms
        <<" ms, approach "<<auto_crouch_approach_px<<" px, hold "<<auto_crouch_hold_ms<<" ms\n";
    if(capture.spray_body_enabled)std::cout<<"[SPRAY_BODY] >= "<<spray_body_shots
        <<" shots -> body "<<capture.spray_body_y_percent<<"% (period "<<spray_body_period_ms<<" ms)\n";
    if(g_human_motion_enabled.load())std::cout<<"[HUMAN_MOTION] enabled (two-stage flick, organic arc, inertia tail, human click cadence)\n";
    while (global_running) {
        struct epoll_event evs[1];
        int nf=epoll_wait(ep,evs,1,500);
        if(nf<0&&errno==EINTR)continue; if(nf<=0)continue;
        uint64_t exp; read(tfd,&exp,sizeof(exp));
        if (pad_mode) {
            pad_tick(cam_fps,padst,pad_dump);   // 手柄拍: 快照 → 触发 → 律 → 合并 → 发布
            continue;
        }
        int16_t x,y;int8_t w,hw;uint16_t b;
        extract_and_clear(state,x,y,w,hw,b);
        if (sim_mode||gadget_mode) {
            std::array<uint8_t,HID_REPORT_LEN> rpt{};
            rpt[0]=2; rpt[1]=sim_mode?LEFT_KEY:uint8_t(b); rpt[2]=uint8_t(b>>8);
            rpt[3]=x&255; rpt[4]=x>>8; rpt[5]=y&255; rpt[6]=y>>8; rpt[7]=w;
            const bool mouse5_reserved=secondary_recoil_slot&&g_aim_enabled.load();
            const bool slot_trigger=mouse5_reserved&&!g_calib_collect.load()&&!g_calib_request.load()&&
                                    (b&BOTH_SIDE_KEYS)!=BOTH_SIDE_KEYS;
            if(secondary_recoil_slot&&weapon_slot.update((b&SIDE_KEY)!=0,slot_trigger,std::chrono::steady_clock::now())){
                recoil_machine=Recoil{};
                g_recoil_reference.store({});
                spray_body_mode.reset();
                g_spray_body_active.store(false,std::memory_order_relaxed);
                if(has_ballistics){
                    const auto next=(g_ballistic_selection.load()&~uint64_t(3))+4+weapon_slot.active();
                    std::lock_guard<std::mutex> lock(g_target.mtx);
                    g_ballistic_selection.store(next);
                    g_target.valid=false;
                }
                std::cout<<"[RECOIL_SLOT] "<<weapon_slot.active()<<'\n';
            }
            const bool cs2_mouse5_reserved=cs2_faction_enabled&&g_aim_enabled.load();
            if(cs2_faction_enabled&&faction_button.update((b&SIDE_KEY)!=0,cs2_mouse5_reserved&&
               !(b&SIDE_KEY2)&&!g_calib_collect.load()&&!g_calib_request.load())){
                const auto next=g_cs2_faction.load()+1;
                {
                    std::lock_guard<std::mutex> lock(g_target.mtx);
                    g_cs2_faction.store(next);
                    g_target.valid=false;
                }
                auto_fire_machine=AutoFire{};
                std::cout<<"[CS2_FACTION] "<<(next&1?"T":"CT")<<std::endl;
            }
            const auto& recoil_config=recoil_configs[weapon_slot.active()];
            auto recoil_step=[&](bool auto_requested) {
                const bool permitted=gadget_mode&&g_aim_enabled.load()&&
                    !g_calib_collect.load()&&!g_calib_request.load()&&!(b&BOTH_SIDE_KEYS);
                const bool physical_left=(b&LEFT_KEY)!=0;
                const bool auto_accepted=g_auto_fire_accepted.load();
                if(weapon_slot.waiting(physical_left||auto_requested||auto_accepted)){
                    RecoilDecision waiting;
                    waiting.reason="waiting_slot_release";
                    return waiting;
                }
                // Even a one-tick press may already have reached the host.
                const bool automatic=!recoil_config.reference_mode&&!physical_left&&auto_accepted;
                const bool firing=automatic||recoil_firing(physical_left,auto_requested,auto_accepted);
                const auto now=std::chrono::steady_clock::now().time_since_epoch();
                const bool hip_armed=recoil_hip_fire&&(g_hip_continuous.load()||(recoil_config.reference_mode&&physical_left));
                const bool hip_trigger=physical_left||(recoil_config.reference_mode&&recoil_hip_fire&&firing);
                const bool view_active=recoil_view_active((b&RIGHT_KEY)!=0,hip_armed,hip_trigger,
                    capture.source!="pc"||pc_capture_valid_until_us.load()>
                        std::chrono::duration_cast<std::chrono::microseconds>(now).count());
                return recoil_machine.step(recoil_config,
                    std::chrono::duration<double,std::milli>(now).count(),
                    permitted,view_active,firing,automatic);
            };
            RecoilDecision recoil;
            if(recoil_config.reference_mode){
                // Use the last request and the completed HID write, before deciding the next request.
                recoil=recoil_step(g_auto_fire_requested.load());
                g_recoil_reference.store(recoil.reference);
            }
            if(capture.spray_body_enabled){
                const bool spray_permitted=gadget_mode&&g_aim_enabled.load()&&
                    !g_calib_collect.load()&&!g_calib_request.load()&&!(b&BOTH_SIDE_KEYS);
                const bool spray_firing=(b&LEFT_KEY)!=0||g_auto_fire_accepted.load();
                const double spray_now_ms=std::chrono::duration<double,std::milli>(
                    std::chrono::steady_clock::now().time_since_epoch()).count();
                const double slot_period=(recoil_config.enabled&&recoil_config.period_ms>0)?
                    recoil_config.period_ms:spray_body_period_ms;
                g_spray_body_active.store(
                    spray_body_mode.step(true,spray_permitted,spray_firing,spray_now_ms,slot_period,spray_body_shots),
                    std::memory_order_relaxed);
            }
            control_apply(cam_fps,rpt.data(),x,y,false,middle_hip_toggle);
            const int ads_delay=sniper_ads_ms[weapon_slot.active()];
            const auto ads_now=std::chrono::duration_cast<std::chrono::microseconds>(
                std::chrono::steady_clock::now().time_since_epoch()).count();
            const bool ads_ready=sniper_ads.ready(weapon_slot.active(),ads_delay,(b&RIGHT_KEY)!=0,ads_now);
            auto active_fire_config=auto_fire_config;
            active_fire_config.enabled|=secondary_auto_fire&&weapon_slot.active()==2;
            bool crouch_approaching=false;
            auto fire=auto_fire_tick(auto_fire_machine,active_fire_config,b,cam_fps,gadget_mode,ads_ready,
                                     auto_crouch_enabled?&crouch_approaching:nullptr,float(auto_crouch_approach_px));
            CrouchDecision crouch;
            if(auto_crouch_enabled){
                static std::mt19937 crouch_rng{std::random_device{}()};
                static bool prev_crouch_press=false;
                static int human_crouch_hold_ms=13;
                const bool ads_now_down=(b&RIGHT_KEY)!=0;
                const bool hip_now=!ads_now_down&&g_hip_continuous.load()&&active_fire_config.hip_enabled;
                const bool crouch_armed=gadget_mode&&g_aim_enabled.load()&&
                    (ads_now_down||hip_now||(b&LEFT_KEY)!=0)&&
                    !(b&SIDE_KEY)&&!g_calib_collect.load()&&!g_calib_request.load();
                const bool crouch_live=active_fire_config.enabled&&!active_fire_config.observe_only;
                const int eff_hold=(auto_crouch_hold_ms==0&&g_human_motion_enabled.load())?human_crouch_hold_ms:auto_crouch_hold_ms;
                crouch=auto_crouch.step(crouch_live,crouch_armed,crouch_approaching,
                                        fire.would_fire&&!active_fire_config.observe_only,
                                        g_auto_fire_accepted.load(),(b&SIDE_KEY2)!=0,
                                        ads_now/1000,auto_crouch_lead_ms,eff_hold);
                if(!crouch.press_crouch&&prev_crouch_press){
                    human_crouch_hold_ms=std::uniform_int_distribution<int>(8,22)(crouch_rng);
                }
                prev_crouch_press=crouch.press_crouch;
                if(crouch.hold_fire){
                    fire.press=false;
                    fire.reason=FireReason::CrouchSettling;
                }
            }
            if(burst_interval_ms){
                fire.press=fire_burst.step(fire.press,(b&LEFT_KEY)!=0,g_auto_fire_accepted.load(),
                                           ads_now/1000,burst_interval_ms,burst_wait_ms,burst_min_shots,burst_max_shots,
                                           g_human_motion_enabled.load());
                if(fire.would_fire&&!auto_fire_config.observe_only&&!fire.press&&fire.reason!=FireReason::CrouchSettling)
                    fire.reason=FireReason::BurstPause;
            }
            g_auto_fire_requested=fire.press;
            uint16_t merged=fire_buttons(b,fire.press);
            if(crouch.press_crouch)merged|=SIDE_KEY2;
            if(capture.auto_flash_height){
                const bool permitted=g_aim_enabled.load()&&!g_calib_collect.load()&&!g_calib_request.load()&&!(b&BOTH_SIDE_KEYS);
                const bool armed=(b&(RIGHT_KEY|LEFT_KEY))||g_auto_fire_accepted.load();
                FlashObservation observation;
                if(permitted&&armed){std::lock_guard<std::mutex> lock(g_flash_observation_mutex);observation=g_flash_observation;}
                const auto now_us=std::chrono::duration_cast<std::chrono::microseconds>(
                    std::chrono::steady_clock::now().time_since_epoch()).count();
                if(auto_flash.step(observation,now_us,g_pc_source_epoch.load(),1000.f/cam_fps,
                                   capture.auto_flash_height,auto_flash_frames,permitted,armed))merged|=SIDE_KEY2;
            }
            if(middle_hip_toggle&&g_aim_enabled.load())merged&=~MIDDLE_KEY;
            if(mouse5_reserved||cs2_mouse5_reserved)merged&=~SIDE_KEY;
            if(gadget_mode){rpt[1]=uint8_t(merged);rpt[2]=uint8_t(merged>>8);}
            if(!recoil_config.reference_mode)recoil=recoil_step(fire.press);
            if (gadget_mode) {
                const auto accepted=hid_gadget_submit(rpt,recoil.dx,recoil.dy,
                    (!recoil_config.reference_mode||recoil_config.combined_mode)&&recoil.active&&!recoil_config.observe_only);
                if(recoil_config.combined_mode)recoil_machine.accept(accepted.first,accepted.second);
            }
            else {
                static unsigned sim_ticks=0;
                if (++sim_ticks%DEFAULT_FREQ==0) {
                    std::cout<<"SIM dx="<<(int16_t)(rpt[3]|(rpt[4]<<8))
                             <<" dy="<<(int16_t)(rpt[5]|(rpt[6]<<8))<<" output=disabled\n";
                }
            }
            if(hip_status.due(std::chrono::steady_clock::now()))
                hip_status.publish_hip(unsigned(g_hip_track_status.load(std::memory_order_relaxed)));
            auto_fire_status(active_fire_config,fire);
            {static auto status_at=std::chrono::steady_clock::now()-std::chrono::seconds(1);
             auto stamp=std::chrono::steady_clock::now();
             if(stamp-status_at>=std::chrono::seconds(1)){
                status_at=stamp;
                std::ostringstream line;line<<"[RECOIL] {\"pid\":"<<getpid()
                  <<",\"weapon_slot\":"<<weapon_slot.active()
                  <<",\"enabled\":"<<(recoil_config.enabled?"true":"false")
                  <<",\"observe_only\":"<<(recoil_config.observe_only?"true":"false")
                  <<",\"mode\":\""<<(recoil_config.combined_mode?"combined":recoil_config.reference_mode?"reference":"direct")<<"\"";
                if(recoil_config.combined_mode)line<<",\"combined_direct_percent\":"<<recoil_config.direct_percent;
                if(ads_delay>=0)line<<",\"sniper_ads_ms\":"<<ads_delay;
                if(capture.ballistics[weapon_slot.active()].enabled()){
                    std::lock_guard<std::mutex> lock(g_target.mtx);
                    const bool valid=g_target.valid&&g_target.fire.ballistic_selection==g_ballistic_selection.load();
                    line<<",\"ballistics\":{\"distance_m\":"<<(valid?g_target.fire.ballistic_distance_m:0)
                        <<",\"lift_px\":"<<(valid?g_target.fire.ballistic_lift*g_target.source.pixels_per_unit:0)<<'}';
                }
                line<<",\"reference_x\":"<<recoil.reference.x<<",\"reference_y\":"<<recoil.reference.y
                  <<",\"active\":"<<(recoil.active?"true":"false")
                  <<",\"round\":"<<recoil.round<<",\"reason\":\""<<recoil.reason<<"\"}\n";
                std::cout<<line.str();}}
            if (motion) {
                motion_ix+=x;motion_iy+=y;
                motion_ox+=(int16_t)(rpt[3]|(rpt[4]<<8));
                motion_oy+=(int16_t)(rpt[5]|(rpt[6]<<8));
                auto stamp=std::chrono::steady_clock::now();
                // 50Hz samples separate source motion from requested and accepted output.
                if (stamp-motion_time>=std::chrono::milliseconds(20)) {
                    auto accepted=g_counts.cum();
                    auto us=std::chrono::duration_cast<std::chrono::microseconds>(stamp.time_since_epoch()).count();
                    motion<<us<<','<<motion_ix<<','<<motion_iy<<','<<motion_ox<<','<<motion_oy<<','<<b<<','
                          <<accepted.first<<','<<accepted.second<<','<<g_aim_enabled.load()<<'\n';
                    motion_ix=motion_iy=motion_ox=motion_oy=0;motion_time=stamp;
                }
            }
            continue;
        }
        hid_report_submit(usb,x,y,w,hw,b,[cam_fps](std::array<uint8_t,HID_REPORT_LEN>& rpt,
                                                   int16_t rx, int16_t ry) {
            control_apply(cam_fps,rpt.data(),rx,ry); });
    }

    global_running=false;
    g_spray_body_active.store(false,std::memory_order_relaxed);
    g_save_cv.notify_all();
    // 输出后端先停 (它持有 UDC 的 raw_gadget 会话), 再停输入读取线程与其它线程
    if (p5g_mode) pad_p5g_stop();
    else if (pad_mode) pad_xinput_stop();
    else if (gadget_mode) hid_gadget_stop();
    else if (!sim_mode) hid_mouse_stop(usb);
    if (pad_reader.joinable()) pad_reader.join();
    hot.join(); ai.join();
    if (do_collect) writer.join();
    close(tfd);close(ep);
    std::cout<<"已停止\n";
    return capture_failed.load()?1:0;
}
