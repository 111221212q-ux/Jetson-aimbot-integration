// ============================================================================
//  control_test — build/control_test 单测 (scripts/compile.sh 构建并执行一次):
//    [1] spd=100 即基线: 干净合成目标下实发 counts 等于基线灵敏度 1 px/count 的
//        手算值 (即 1 count = 1 px), 且不顶 ±120 的量化钳制
//    [2] 逐轴独立: spdx 翻倍 → x 的 counts 翻倍而 y 不变; 反之只有 spdy 动 y
//    [3] ADS 当拍切换: 右键按下那一拍即整套换 adsspd 那一对, 并把键位状态导出到
//        g_ads_down 供逐帧消费者取同一状态
//    [4] 三消费者共用同一份逐轴有效灵敏度 s_hid_now: 注入换算 (v·TICK_MS/s)、
//        在飞补偿 (s·Δcounts) 与估计器自身运动补偿 (预测减法/清洗创新/自身加速度
//        活动门) 在同一状态下取同一值, 且随 spd 成比例变化
//    [5] 夹取: spd_clamp 的 [SPD_MIN, SPD_MAX] 带 (CLI 与热参共用的唯一定义点)
//    [6] 热参路径: spdx 改后下一拍生效; 非数值与不在白名单里的 key 被拒绝
//    [7] 标定回写: 三套输出各写各的延迟 VAR (整体逐字比对: 只动自己那一格的那一个
//        字符区间), 模板的守卫写法与行内注释原样保住; 裸行/缺行两种落点各有一种写法
//  全部断言通过输出 ALL PASS 并返回 0; 任一断言失败返回非零 (compile.sh 的 set -e
//  终止编译)。
// ============================================================================

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <fstream>
#include <functional>
#include <iostream>
#include <iterator>
#include <limits>
#include <string>

#include <sys/stat.h>
#include <unistd.h>

#include "core/calib.h"
#include "core/auto_crouch.h"
#include "core/fire_burst.h"
#include "core/human_motion.h"
#include "core/spray_body.h"
#include "core/target_lock.h"
#include "../../scripts/test/target_lock_cases.h"
#include "../../scripts/test/auto_fire_cases.h"
#include "core/jpeg_roi.h"
#include "core/trt.h"
#include <opencv2/imgcodecs.hpp>
#include "core/control.h"
#include "core/estimator.h"
#include "core/state.h"
#include "io/calib_run.h"      // CAL_VAR_HID/CAL_VAR_PAD/CAL_VAR_P5G (回写 VAR 名)
#include "io/hotctl.h"

static int g_fail = 0;

#define CHECK(cond, msg) do { \
    if (cond) { std::cout << "  ok  " << msg << "\n"; } \
    else { std::cerr << "  FAIL " << msg << "\n"; ++g_fail; } \
} while (0)

// 与律同式的设计量: kp = 2ζ·wn, wn = (90°−PM)π/180/L (L = 本测注入的标定延迟)
static const double T_L = 50.0;
static double kp_for(double L_ms) {
    return 2.0 * (double)FF_ZETA * (90.0 - (double)FF_PM_DEG) * 3.14159265358979
           / 180.0 / L_ms;
}
// 实发 counts 的期望 = trunc(v·TICK_MS/s_eff)
static int counts_expected(double v_px_per_ms, double s_eff) {
    return (int)std::trunc(v_px_per_ms * (double)TICK_MS / s_eff);
}
// 律对静止目标的该轴命令 (px/ms): v = kp·(目标 px − 在飞像素) — 由 header 常量导出
static double cmd_px(double px, double in_flight_px) { return kp_for(T_L) * (px - in_flight_px); }

// 账本推进到指定的累计 counts (add 记增量)
static void ledger_set(std::chrono::steady_clock::time_point t, long long cx, long long cy) {
    auto cur = g_counts.cum();
    g_counts.add(t, (int)(cx - cur.first), (int)(cy - cur.second));
}
// 查询时刻 tq 两侧放一对**同累计值**的采样 (at() 在两点间线性插值, 两侧同值 ⇒
//   查询值与之逐位相等)。查询时刻落在 Lc 的 float 舍入之内, 只在单侧放点会插出
//   半程值, 故平台的宽度 (2ms) 远大于该舍入。
static void ledger_plateau(std::chrono::steady_clock::time_point tq, long long cx, long long cy) {
    ledger_set(shift_ms(tq, -2.0), cx, cy);
    ledger_set(shift_ms(tq, 2.0), cx, cy);
}

// 透传一拍: 清零跨拍静态量 (量化余量/积分器/标定相位) 与账本
static void reset_tick() {
    g_aim_enabled.store(false);
    uint8_t r[HID_REPORT_LEN] = {};
    control_apply(120, r, 0, 0);
    g_counts.clear();
}

// 设置一个干净目标: 静止 (v̂=â=0)、无 CUSUM 告警
static void arm_target(float px, float py) {
    std::lock_guard<std::mutex> lk(g_target.mtx);
    g_target.px = px; g_target.py = py;
    g_target.vx = 0; g_target.vy = 0;
    g_target.ax_e = 0; g_target.ay_e = 0; g_target.cs = 0;
    g_target.last_dt = 1000.0f / 120.0f;
    g_target.last_alpha = PRED_ALPHA0; g_target.last_beta = PRED_BETA0;
    g_target.l_est_ms = (float)T_L;
    g_target.valid = true;
    g_target.source = {};
    g_target.ads_only = false;
    g_target.t_pub = shift_ms(std::chrono::steady_clock::now(), -10.0);
}

// 被考察的一拍: 键位 → 报文 → 取实发 counts (int16 LE)
static void fire_tick(uint16_t btn, int& cx, int& cy) {
    uint8_t r[HID_REPORT_LEN] = {};
    r[1] = (uint8_t)(btn & 0xFF); r[2] = (uint8_t)(btn >> 8);
    g_aim_enabled.store(true);
    control_apply(120, r, 0, 0);
    cx = (int)(int16_t)(r[3] | (r[4] << 8));
    cy = (int)(int16_t)(r[5] | (r[6] << 8));
}

// 一次完整测量: 清态 → (可选)植入在飞 counts → 设目标 → 报键位 → 取 counts
static void measure(float px, float py, uint16_t btn, int& cx, int& cy,
                    const std::function<void(std::chrono::steady_clock::time_point)>& seed
                        = nullptr) {
    reset_tick();
    arm_target(px, py);
    if (seed) {
        std::lock_guard<std::mutex> lk(g_target.mtx);
        seed(g_target.t_pub);
    }
    fire_tick(btn, cx, cy);
}

int main() {
    std::cout << "== control_test: 拉枪速度倍率 (spd) 落点 ==\n";
    g_max_v.store(20.0f);                 // 抬高速度帽: 本测考察换算刻度, 不考察钳制
    g_fov_radius.store(1000.0f);          // 扩大 FOV: 免积分器重置路径
    g_aim_mode.store(2);                  // -k both: 左键与右键都触发
    g_spd_x.store(SPD_BASE); g_spd_y.store(SPD_BASE);
    g_ads_spd_x.store(SPD_BASE); g_ads_spd_y.store(SPD_BASE);

    std::cout << "[source] Source deadlines and disconnect epochs\n";
    {
        int cx=0,cy=0;
        measure(180,0,LEFT_KEY,cx,cy);
        CHECK(cx>0,"Legacy camera source remains active");
        for(bool expired:{false,true}){
            reset_tick();arm_target(180,0);g_pc_source_epoch=9;
            auto now=std::chrono::duration_cast<std::chrono::microseconds>(std::chrono::steady_clock::now().time_since_epoch()).count();
            {std::lock_guard<std::mutex> lock(g_target.mtx);g_target.source={expired?9u:8u,now+(expired?-1000:100000)};}
            fire_tick(LEFT_KEY,cx,cy);CHECK(cx==0&&cy==0,"Expired/disconnected source suppresses correction");
        }
        reset_tick();arm_target(180,0);
        auto now=std::chrono::duration_cast<std::chrono::microseconds>(std::chrono::steady_clock::now().time_since_epoch()).count();
        {std::lock_guard<std::mutex> lock(g_target.mtx);g_target.source={9,now+100000,8.333f,4.0f/3};}
        fire_tick(LEFT_KEY,cx,cy);CHECK(cx>0,"Fresh current stream allows correction");
        reset_tick();arm_target(0,0);g_pc_source_epoch=0;
    }

    std::cout << "[1] spd=100 即基线 (1 count = 1 px)\n";
    {
        const double v = cmd_px(180.0, 0.0);
        int cx = 0, cy = 0;
        measure(180.0f, 0.0f, LEFT_KEY, cx, cy);
        std::printf("      vcx=%.4f px/ms → counts=(%d,%d); 基线尺度 %d\n",
                    v, cx, cy, counts_expected(v, S_HID_BASE));
        CHECK(cx == counts_expected(v, S_HID_BASE),
              "spd=100: 实发 counts = 基线灵敏度 (1 px/count) 下算出的值");
        CHECK(cx == (int)std::trunc(v) && cx > 0,
              "spd=100: 一拍 1 count = 1 px —— 实发 counts 就是命令的像素数");
        CHECK(std::abs(cx) < 120, "counts 远小于 ±120 量化钳制 (换算错到别的刻度会顶到 120)");
        CHECK(cy == 0, "静止目标的另一轴不发 counts");
    }

    std::cout << "[1b] 纯透传 (-a n): 不注入任何 counts\n";
    {
        g_aim_enabled.store(false);
        uint8_t r[HID_REPORT_LEN] = {};
        r[1] = (uint8_t)(LEFT_KEY & 0xFF);
        control_apply(120, r, -37, 19);
        const int cx = (int)(int16_t)(r[3] | (r[4] << 8));
        const int cy = (int)(int16_t)(r[5] | (r[6] << 8));
        CHECK(cx == -37 && cy == 19,
              "接管关闭: 报文位移 = 真实鼠标位移逐位 (律的注入与倍率一概不参与)");
        g_aim_enabled.store(true);
    }

    std::cout << "[2] 逐轴独立 (spdx 只管 x, spdy 只管 y)\n";
    {
        const double v = cmd_px(180.0, 0.0);
        const int base = counts_expected(v, S_HID_BASE);
        const int dbl  = counts_expected(v, S_HID_BASE * 100.0 / 200.0);
        int cx = 0, cy = 0;
        g_spd_x.store(200); g_spd_y.store(100);
        measure(180.0f, 180.0f, LEFT_KEY, cx, cy);
        std::printf("      spdx=200 spdy=100 → counts=(%d,%d); 期望 (%d,%d)\n", cx, cy, dbl, base);
        CHECK(cx == dbl, "spdx=200: x 有效灵敏度减半 → 同一命令的 counts 翻倍");
        CHECK(cy == base, "spdy=100: y 与基线相同 (x 的倍率不串到 y)");
        g_spd_x.store(100); g_spd_y.store(200);
        measure(180.0f, 180.0f, LEFT_KEY, cx, cy);
        CHECK(cx == base, "spdx=100: x 回到基线 (y 的倍率不串到 x)");
        CHECK(cy == dbl, "spdy=200: y 的 counts 翻倍");
        g_spd_x.store(400);
        measure(180.0f, 180.0f, LEFT_KEY, cx, cy);
        CHECK(cx == counts_expected(v, S_HID_BASE * 100.0 / 400.0),
              "spdx=400: counts 随显示值走完整区间, 无隐藏比例");
        g_spd_x.store(SPD_BASE); g_spd_y.store(SPD_BASE);
    }

    std::cout << "[3] ADS 键: 按住那一拍整套换 adsspd\n";
    {
        const double v = cmd_px(180.0, 0.0);
        int cx = 0, cy = 0;
        const int base = counts_expected(v, S_HID_BASE);
        g_ads_spd_x.store(200); g_ads_spd_y.store(400);
        measure(180.0f, 180.0f, LEFT_KEY, cx, cy);
        CHECK(!ads_down(), "只按左键: 导出的 ADS 状态 = 未按住");
        CHECK(cx == base && cy == base, "只按左键: 用腰射对 spdx/spdy (100/100)");
        measure(180.0f, 180.0f, (uint16_t)(LEFT_KEY | RIGHT_KEY), cx, cy);
        std::printf("      按住右键那拍 → counts=(%d,%d); ADS 期望 (%d,%d)\n", cx, cy,
                    counts_expected(v, S_HID_BASE * 100.0 / 200.0),
                    counts_expected(v, S_HID_BASE * 100.0 / 400.0));
        CHECK(ads_down(), "按住右键那一拍: 导出的 ADS 状态 = 按住");
        CHECK(cx == counts_expected(v, S_HID_BASE * 100.0 / 200.0),
              "按住那一拍 x 即用 adsspdx (200), 无需再过一拍");
        CHECK(cy == counts_expected(v, S_HID_BASE * 100.0 / 400.0),
              "按住那一拍 y 即用 adsspdy (400), 逐轴独立");
        g_ads_spd_x.store(SPD_BASE); g_ads_spd_y.store(SPD_BASE);
    }

    std::cout << "[4] 三消费者共用同一份逐轴有效灵敏度\n";
    {
        const double v = cmd_px(180.0, 0.0);
        const float s100 = s_hid_now(false, 0);
        int cx = 0, cy = 0;
        measure(180.0f, 0.0f, LEFT_KEY, cx, cy);
        CHECK(std::fabs((double)cx * s100 - v * (double)TICK_MS) < 1.0,
              "注入换算: counts × s_hid_now = 命令的像素数 (同一刻度)");
        // 在飞补偿: 飞行窗内植入 5 counts → 折成像素后从 ê 里减掉
        const auto seed_flight = [](std::chrono::steady_clock::time_point tp) {
            const auto tq = shift_ms(tp, -(double)((float)T_L * PRED_L_COMP));
            ledger_plateau(tq, 0, 0);                   // 窗外基准: 查询值 = 0
            ledger_set(shift_ms(tq, 4.0), 5, 0);        // 窗内: 在飞 5 counts
        };
        int ax = 0, ay = 0;
        measure(180.0f, 0.0f, LEFT_KEY, ax, ay, seed_flight);
        const int exp100 = counts_expected(cmd_px(180.0, 5.0 * s100), s100);
        std::printf("      在飞 5 counts: spd=100 → counts=%d (无在飞时 %d); 期望 %d\n",
                    ax, cx, exp100);
        CHECK(ax == exp100,
              "在飞补偿: 5 counts 以 s_hid_now 折成像素 (spd=100 即 5px) 从 ê 里减掉");
        g_spd_x.store(200);
        measure(180.0f, 0.0f, LEFT_KEY, ax, ay, seed_flight);
        const float s200 = s_hid_now(false, 0);
        CHECK(std::fabs(s200 * 2.0f - s100) < 1e-6f, "spd 翻倍 → 该轴有效灵敏度减半");
        CHECK(ax == counts_expected(cmd_px(180.0, 5.0 * s200), s200),
              "在飞补偿随 spd 成比例变化 (命令放大多少, 补偿跟随多少)");
        g_spd_x.store(SPD_BASE);
        // 估计器自身运动补偿: 帧窗内植入已知 counts, 发布值可精确手算
        //   (首拍后 fx=fvx=0 ⇒ px_pred = −s_x·Δcounts, inx = 观测 − px_pred)。
        //   换算比例由估计器按输出模式与 spd 自己取 (io/pad_output.h 的
        //   own_motion_scale), 故这里改 spd 原子而不传比例。
        const auto est_case = [](int spd, float& out_px, float& out_py) {
            g_spd_x.store(spd); g_spd_y.store(spd);
            EstimatorState est;
            g_counts.clear();
            auto t0 = std::chrono::steady_clock::now();
            estimator_step(est, t0, true, 0.0f, 0.0f, (float)T_L, 20.0f);
            auto t1 = shift_ms(t0, 10.0);
            ledger_plateau(shift_ms(t1, -65.0), 0, 0);      // 飞行窗 [t1−65, t1−55]:
            ledger_set(shift_ms(t1, -60.0), 10, 4);         //   窗内 Δcounts = (10,4)
            ledger_plateau(shift_ms(t1, -55.0), 10, 4);
            estimator_step(est, t1, true, -8.0f, -3.0f, (float)T_L, 20.0f);
            std::lock_guard<std::mutex> lk(g_target.mtx);
            out_px = g_target.px; out_py = g_target.py;
        };
        const float alpha = std::min(0.90f, PRED_ALPHA0 * 10.0f / PRED_DT0);
        // fx = −s·Δcounts + α·(观测 + s·Δcounts)
        const auto pred = [&](float s, float counts, float obs) {
            return -s * counts + alpha * (obs + s * counts);
        };
        float px1, py1, px2, py2;
        est_case(SPD_BASE, px1, py1);
        est_case(SPD_BASE * 2, px2, py2);                   // spd=200 → 有效灵敏度减半
        g_spd_x.store(SPD_BASE); g_spd_y.store(SPD_BASE);
        std::printf("      估计器 s=%.2f → (%.3f,%.3f); s=%.2f → (%.3f,%.3f); 手算 (%.3f,%.3f)/(%.3f,%.3f)\n",
                    s100, px1, py1, s100 * 0.5f, px2, py2,
                    pred(s100, 10.0f, -8.0f), pred(s100, 4.0f, -3.0f),
                    pred(s100 * 0.5f, 10.0f, -8.0f), pred(s100 * 0.5f, 4.0f, -3.0f));
        CHECK(std::fabs(px1 - pred(s100, 10.0f, -8.0f)) < 1e-3f
              && std::fabs(py1 - pred(s100, 4.0f, -3.0f)) < 1e-3f,
              "估计器自身运动补偿: 预测减法的逐轴 s 与注入同一份 (发布值与手算相符)");
        CHECK(std::fabs(px2 - pred(s100 * 0.5f, 10.0f, -8.0f)) < 1e-3f
              && std::fabs(py2 - pred(s100 * 0.5f, 4.0f, -3.0f)) < 1e-3f,
              "估计器补偿随 spd 成比例变化 (与注入/在飞补偿同源)");
        CHECK(std::fabs((px2 - px1) - 10.0f * (1.0f - alpha) * (s100 * 0.5f)) < 1e-3f,
              "该轴变化量 = Δcounts·(1−α)·|Δs|: 刻度确实进到了预测减法, 而非只改了个变量");

        const auto observed_motion = [](bool aligned, bool repeated) {
            using namespace std::chrono;
            const auto t0=steady_clock::now();
            const auto first=t0-40ms, second=t0-30ms;
            auto to_us=[](steady_clock::time_point t) {
                return duration_cast<microseconds>(t.time_since_epoch()).count();
            };
            g_counts.clear();
            ledger_set(t0-66ms,0,0);
            ledger_set(t0-40ms,0,0);
            ledger_set(t0-35ms,12,7);
            ledger_set(t0-30ms,12,7);
            EstimatorState est;
            estimator_step(est,t0,true,0,0,T_L,20,false,false,nullptr,{},false,aligned?to_us(first):0);
            const auto stamp=repeated?first:second;
            estimator_step(est,t0+10ms,true,-12,-7,T_L,20,false,false,nullptr,{},false,aligned?to_us(stamp):0);
            return std::pair<float,float>{est.fvx,est.fvy};
        };
        const auto baseline=observed_motion(false,false), aligned=observed_motion(true,false);
        CHECK(std::fabs(aligned.first)<1e-3f&&baseline.first<-.01f,
              "抓屏时刻覆盖实际 X 位移，静止目标的估计速度为零");
        CHECK(aligned.second==baseline.second,"横向时刻不会改变 Y 速度估计");
        CHECK(observed_motion(true,true)==baseline,"重复的抓屏时刻使用原有账本查询窗口");
    }

    std::cout << "[5] spd 夹取带 [SPD_MIN, SPD_MAX]\n";
    {
        CHECK(spd_clamp(0) == SPD_MIN && spd_clamp(-5) == SPD_MIN,
              "0 与负数 → 夹到下限 (防误输入)");
        CHECK(spd_clamp(SPD_MAX + 1) == SPD_MAX && spd_clamp(999999) == SPD_MAX,
              "超上限 → 夹到上限");
        CHECK(spd_clamp(100) == 100 && spd_clamp(105) == 105 && spd_clamp(2000) == 2000,
              "带内取值一一保留 (整数步进 105/109 的用法)");
        CHECK(s_hid_eff(5) == 20.0f && s_hid_eff(2000) == 0.05f,
              "有意义的带 5..2000 = 有效灵敏度 20–0.05 px/count (本库灵敏度设计带)");
        CHECK(s_hid_eff(SPD_BASE) == S_HID_BASE && gain_pad_eff(SPD_BASE) == GAIN_PAD_BASE,
              "100 = 基线: 有效值与 base 常量相等 (hid 1.0 px/count, pad 3000 px/s)");
    }

    std::cout << "[6] 热参路径 (spdx 下一拍生效; 非法值被拒绝)\n";
    {
        CHECK(hotctl_apply("spdx", "150") && g_spd_x.load() == 150,
              "spdx=150 被接受并写入");
        const double v = cmd_px(180.0, 0.0);
        int cx = 0, cy = 0;
        measure(180.0f, 0.0f, LEFT_KEY, cx, cy);
        CHECK(cx == counts_expected(v, S_HID_BASE * 100.0 / 150.0),
              "热参改 spdx 后下一拍即生效 (无需重启/重标定)");
        CHECK(hotctl_apply("adsspdy", "90") && g_ads_spd_y.load() == 90,
              "adsspdy 逐轴独立写入");
        g_spd_x.store(SPD_BASE);
        const int keep = g_spd_x.load();
        CHECK(!hotctl_apply("spdx", "abc") && g_spd_x.load() == keep,
              "spdx=abc 被拒绝且不改动现值 (非数值)");
        CHECK(!hotctl_apply("spdx", "1e3x") && g_spd_x.load() == keep,
              "spdx=1e3x 被拒绝 (整对消费, 尾随垃圾不收)");
        CHECK(!hotctl_apply("spd", "5") && !hotctl_apply("s", "5"),
              "未知 key (拼错的 spd 与单字母缩写 s) 被拒绝");
        CHECK(hotctl_apply("spdx", "0") && g_spd_x.load() == SPD_MIN,
              "热参侧的越界值同样被夹取 (与 CLI 同一个 spd_clamp)");
        g_spd_x.store(SPD_BASE); g_ads_spd_y.store(SPD_BASE);
        CHECK(!hotctl_apply("aim", "yes") && !hotctl_apply("k", "up"),
              "既有键的非法值照旧被拒绝 (白名单语义未变)");
    }

    std::cout << "[7] 标定回写: 三套输出各写各的延迟 VAR + 守卫写法原样保住\n";
    {
        const std::string path = "/tmp/control_test_script.sh";
        // 脚本头 = 模板形态: 三格延迟各一行 —— 两行守卫写法 (一行带行内注释), 一行裸赋值,
        // 另有一行无关的守卫 VAR (它必须逐字不动)。三种落点各验一次, 比对是整文件逐字的
        // (回写只该动自己那一格的那一个字符区间)
        const std::string head = "#!/bin/bash\n"
            "MAX_SPEED=\"${MAX_SPEED:-2000}\"\n"
            "HID_L_EST=\"${HID_L_EST:-60.0}\"\n"
            "PAD_L_EST=\"${PAD_L_EST:-60.0}\"    # 手柄槽\n"
            "P5G_L_EST=60.0\n";
        { std::ofstream o(path, std::ios::trunc); o << head; }
        ::chmod(path.c_str(), 0755);
        const auto slurp = [&]() {
            std::ifstream in(path);
            return std::string((std::istreambuf_iterator<char>(in)),
                               std::istreambuf_iterator<char>()); };
        CHECK(persist_calibration(path, CAL_VAR_HID, 42.5f) && slurp() ==
              "#!/bin/bash\n"
              "MAX_SPEED=\"${MAX_SPEED:-2000}\"\n"
              "HID_L_EST=\"${HID_L_EST:-42.5}\"\n"
              "PAD_L_EST=\"${PAD_L_EST:-60.0}\"    # 手柄槽\n"
              "P5G_L_EST=60.0\n",
              "hid 槽写在自己那一格, 守卫写法与其余每一行逐字保留");
        CHECK(persist_calibration(path, CAL_VAR_PAD, 77.0f) && slurp() ==
              "#!/bin/bash\n"
              "MAX_SPEED=\"${MAX_SPEED:-2000}\"\n"
              "HID_L_EST=\"${HID_L_EST:-42.5}\"\n"
              "PAD_L_EST=\"${PAD_L_EST:-77.0}\"    # 手柄槽\n"
              "P5G_L_EST=60.0\n",
              "pad 槽: 守卫与行内注释同时保住 (已标定的 hid 槽不受影响)");
        CHECK(persist_calibration(path, CAL_VAR_P5G, 61.0f) && slurp() ==
              "#!/bin/bash\n"
              "MAX_SPEED=\"${MAX_SPEED:-2000}\"\n"
              "HID_L_EST=\"${HID_L_EST:-42.5}\"\n"
              "PAD_L_EST=\"${PAD_L_EST:-77.0}\"    # 手柄槽\n"
              "P5G_L_EST=61.0\n",
              "p5g 槽: 裸赋值行按裸赋值回写 (不凭空造守卫, 行数不变)");
        CHECK(persist_calibration(path, CAL_VAR_P5G, 58.0f) && slurp() ==
              "#!/bin/bash\n"
              "MAX_SPEED=\"${MAX_SPEED:-2000}\"\n"
              "HID_L_EST=\"${HID_L_EST:-42.5}\"\n"
              "PAD_L_EST=\"${PAD_L_EST:-77.0}\"    # 手柄槽\n"
              "P5G_L_EST=58.0\n",
              "重复回写仍落在那一格 (是替换不是追加)");
        struct stat st{};
        ::stat(path.c_str(), &st);
        CHECK((st.st_mode & 0777) == 0755, "原子替换保留执行位");
        { std::ofstream o(path, std::ios::trunc);
          o << "#!/bin/bash\nHID_L_EST=\"${HID_L_EST:-60.0}\"\n"; }   // 缺行情形
        CHECK(persist_calibration(path, CAL_VAR_P5G, 58.0f)
              && slurp() == "#!/bin/bash\nHID_L_EST=\"${HID_L_EST:-60.0}\"\nP5G_L_EST=58.0\n",
              "缺行 → 追加 (写的是调用方给的 VAR 名, 与 webui 追加同一种写法)");
        ::unlink(path.c_str());
    }

    std::cout << "[8] Endpoint accounting: computed reports are not accepted writes\n";
    {
        reset_tick();
        arm_target(80,40);
        g_aim_enabled=true;
        uint8_t report[HID_REPORT_LEN]={};
        report[1]=LEFT_KEY;
        control_apply(120,report,0,0,false);
        CHECK((int16_t)(report[3]|(report[4]<<8))!=0,"Simulation computes a nonzero command");
        CHECK(g_counts.cum().first==0&&g_counts.cum().second==0,"No movement enters the ledger before acceptance");
        int x=(int16_t)(report[3]|(report[4]<<8)),y=(int16_t)(report[5]|(report[6]<<8));
        g_counts.add(std::chrono::steady_clock::now(),x,y);
        CHECK(g_counts.cum().first==x&&g_counts.cum().second==y,"Accepted movement enters the ledger exactly once");
    }
    std::cout << "[9] Any-button aim trigger includes middle and retains existing modes\n";
    {
        g_spd_x=SPD_BASE;g_spd_y=SPD_BASE;
        CHECK(hotctl_apply("k","any")&&g_aim_mode.load()==3,"Hot parameter accepts all three mouse buttons");
        for(uint16_t button:{LEFT_KEY,RIGHT_KEY,MIDDLE_KEY}){
            reset_tick();arm_target(80,40);g_aim_enabled=true;
            uint8_t report[HID_REPORT_LEN]={};report[1]=button;
            control_apply(120,report,0,0,false);
            CHECK((int16_t)(report[3]|(report[4]<<8))!=0,"Left/right/middle can trigger auxiliary movement");
            CHECK(report[1]==button,"Original click bits remain in the report");
        }
        reset_tick();g_aim_mode=2;
        usleep((KEEP_ALIVE_MS+1)*1000);
        arm_target(80,40);g_aim_enabled=true;
        uint8_t report[HID_REPORT_LEN]={};report[1]=MIDDLE_KEY;
        control_apply(120,report,0,0,false);
        CHECK(report[3]==0&&report[4]==0,"Existing both mode remains left/right only");
    }
    std::cout << "[middle] Hip tracking latch, ADS fallback and output guards\n";
    {
        reset_tick();
        g_aim_mode=3;
        auto tick=[](uint16_t buttons){
            uint8_t report[HID_REPORT_LEN]={};
            report[1]=uint8_t(buttons);
            control_apply(120,report,0,0,false,true);
            return (int16_t)(report[3]|(report[4]<<8));
        };
        arm_target(100,0);
        {std::lock_guard<std::mutex> lock(g_target.mtx);g_target.fire.enemy=true;}
        g_aim_enabled=true;
        CHECK(tick(0)==0&&!g_hip_continuous.load(),"Starts with the latch off");
        CHECK(g_hip_track_status.load()==HipTrackStatus::Off,"Overlay reports the latch off");
        CHECK(tick(MIDDLE_KEY)>0&&g_hip_continuous.load(),"Middle press enables hip tracking");
        CHECK(g_hip_track_status.load()==HipTrackStatus::Tracking,"Overlay reports an eligible target");
        CHECK(tick(MIDDLE_KEY)>0&&tick(0)>0,"Holding and releasing leave the latch on");
        tick(RIGHT_KEY);
        CHECK(g_hip_track_status.load()==HipTrackStatus::Paused,"Overlay pauses during ADS");
        {std::lock_guard<std::mutex> lock(g_target.mtx);g_target.fire.enemy=false;}
        CHECK(tick(0)==0,"A non-enemy cannot receive continuous correction");
        CHECK(g_hip_track_status.load()==HipTrackStatus::Waiting,"Overlay waits without an eligible target");
        {std::lock_guard<std::mutex> lock(g_target.mtx);g_target.fire.enemy=true;g_target.source={1,1};}
        CHECK(tick(0)==0,"An expired frame cannot receive continuous correction");
        arm_target(100,0);
        CHECK(tick(MIDDLE_KEY)==0&&!g_hip_continuous.load(),"Second press stops immediately");
        CHECK(tick(MIDDLE_KEY)==0&&tick(0)==0,"Held second press cannot rearm");
        CHECK(tick(RIGHT_KEY)>0&&!g_hip_continuous.load(),"Ordinary ADS trigger still works");
        tick(MIDDLE_KEY);
        g_aim_enabled=false;
        CHECK(tick(MIDDLE_KEY)==0&&!g_hip_continuous.load(),"Passthrough clears the latch");
        CHECK(g_hip_track_status.load()==HipTrackStatus::Disabled,"Overlay reports passthrough");
        g_aim_enabled=true;
        CHECK(tick(MIDDLE_KEY)==0,"Re-enabling while held does not rearm");
        reset_tick();g_aim_mode=2;
    }
    std::cout << "[micro] Output strength scales both axes and leaves physical movement intact\n";
    {
        int full_x=0,full_y=0,half_x=0,half_y=0;
        g_aim_mode=2;
        for(uint16_t trigger:{LEFT_KEY,RIGHT_KEY}){
            g_aim_output_scale=1;
            measure(240,120,trigger,full_x,full_y);
            g_aim_output_scale=.5f;
            measure(240,120,trigger,half_x,half_y);
            CHECK(full_x>1&&full_y>1,"Full-strength response moves both axes");
            CHECK(std::abs(2*half_x-full_x)<=1&&std::abs(2*half_y-full_y)<=1,
                  "Half strength halves the quantized correction on both axes");
        }
        g_aim_output_scale=0;
        reset_tick();arm_target(240,120);g_aim_enabled=true;
        uint8_t report[HID_REPORT_LEN]={};report[1]=LEFT_KEY;
        control_apply(120,report,7,-3,false);
        CHECK((int16_t)(report[3]|(report[4]<<8))==7&&
              (int16_t)(report[5]|(report[6]<<8))==-3,"Zero strength only emits physical movement");
        g_aim_output_scale=1;reset_tick();
    }
    std::cout << "[output cap] Saturation before micro strength\n";
    {
        const float old_max_v=g_max_v.load();
        const int old_spd_x=g_spd_x.load(),old_spd_y=g_spd_y.load();
        g_spd_x=g_spd_y=100;
        g_max_v=2;
        auto move=[&](float x,float y){
            reset_tick();arm_target(x,y);g_aim_enabled=true;
            int dx=0,dy=0;
            fire_tick(LEFT_KEY,dx,dy);
            return std::make_pair(dx,dy);
        };
        CHECK(move(240,-240)==std::make_pair(2,-2),"The default command ceiling follows -x on both axes");
        const auto small=move(48,-48);
        g_aim_output_limit=4;
        CHECK(move(240,-240)==std::make_pair(4,-4),"The output override doubles both saturated mouse axes");
        CHECK(move(48,-48)==small,"Commands below the nominal ceiling are unaffected");
        g_aim_output_scale=.5f;
        CHECK(move(240,-240)==std::make_pair(2,-2),"The strength multiplier follows final saturation");
        g_aim_output_scale=1;g_aim_output_limit=0;
        g_max_v=old_max_v;g_spd_x=old_spd_x;g_spd_y=old_spd_y;
        reset_tick();
    }
    std::cout << "[10] Response preference, hot cap reduction and track epoch\n";
    {
        g_response_scale=1;g_integral_cap_scale=1;
        reset_tick();arm_target(80,0);g_aim_enabled=true;
        float base=0,y=0,soft=0;
        control_apply_pad(120,LEFT_KEY,base,y);
        reset_tick();arm_target(80,0);g_aim_enabled=true;
        CHECK(hotctl_apply("response","0.8"),"Response preference accepted");
        control_apply_pad(120,LEFT_KEY,soft,y);
        CHECK(std::fabs(soft/base-.8f)<1e-4f,"First response P command is 80 percent");
        for(int i=0;i<1000;++i)control_apply_pad(120,LEFT_KEY,soft,y);
        CHECK(hotctl_apply("i_cap","0"),"Zero integral cap is supported");
        control_apply_pad(120,LEFT_KEY,soft,y);
        CHECK(std::fabs(soft-base*.8f)<1e-4f,"Shrinking cap removes stored I before output");
        CHECK(!hotctl_apply("response","nan")&&!hotctl_apply("response","0")&&
              !hotctl_apply("i_cap","-1"),"Invalid response/cap tokens rejected");
        g_response_scale=1;g_integral_cap_scale=1;
        for(int i=0;i<1000;++i)control_apply_pad(120,LEFT_KEY,soft,y);
        {std::lock_guard<std::mutex> lk(g_target.mtx);++g_target.epoch;}
        control_apply_pad(120,LEFT_KEY,soft,y);
        CHECK(std::fabs(soft-base)<1e-4f,"Track epoch discards previous target integral");
        EstimatorState estimator;
        estimator.filt_init=true;estimator.fvx=3;estimator.fvy=-2;
        estimator.ax_e=1;estimator.ybar_x=1;
        uint64_t epoch;
        {std::lock_guard<std::mutex> lk(g_target.mtx);epoch=g_target.epoch;}
        estimator_step(estimator,std::chrono::steady_clock::now(),true,12,8,60,2,true);
        CHECK(estimator.fx==12&&estimator.fy==8&&estimator.fvx==0&&estimator.fvy==0&&
              estimator.ax_e==0&&estimator.ybar_x==0,"Reseeding clears previous velocity and acceleration");
        {std::lock_guard<std::mutex> lk(g_target.mtx);
         CHECK(g_target.epoch==epoch+1&&g_target.vx==0&&g_target.px==12,
               "New epoch and fresh prediction publish together");}
        auto velocity_command=[&](float ff){
            reset_tick();arm_target(-.25f*float(T_L)*PRED_L_COMP,0);g_aim_enabled=true;
            {std::lock_guard<std::mutex> lk(g_target.mtx);
             g_target.vx=.25f;g_target.t_pub=std::chrono::steady_clock::now();}
            g_feedforward_scale=ff;
            float vx=0,vy=0;control_apply_pad(120,LEFT_KEY,vx,vy);return vx;
        };
        float full=velocity_command(1),quarter=velocity_command(.25f),off=velocity_command(0);
        CHECK(std::fabs(full-.25f)<.02f&&std::fabs(quarter-.0625f)<.02f&&std::fabs(off)<.02f,
              "Feedforward preference scales the velocity contribution independently");
        CHECK(hotctl_apply("ff_scale","3")&&!hotctl_apply("ff_scale","nan")&&
              !hotctl_apply("ff_scale","3.1")&&g_feedforward_scale==3,"Feedforward hot parameter validates its range");
        g_feedforward_scale=1;
    }
    std::cout << "[PID] Independent gains and derivative reset\n";
    {
        CHECK(hotctl_apply("p_scale","0.5")&&hotctl_apply("i_scale","0")&&
              hotctl_apply("hip_response","1.0")&&hotctl_apply("hip_p_scale","0.25")&&
              hotctl_apply("hip_i_scale","0"),"Both stances accept independent P and I");
        const auto command=[](uint16_t trigger){
            float x=0,y=0;
            control_apply_pad(120,trigger,x,y);
            return x;
        };
        reset_tick();arm_target(24,0);g_aim_enabled=true;
        const float ads=command(RIGHT_KEY);
        CHECK(std::fabs(ads-cmd_px(24,0)*.5)<1e-4&&
              std::fabs(command(LEFT_KEY)-cmd_px(24,0)*.25)<1e-4,
              "Stances apply the selected P independently");
        CHECK(std::fabs(command(RIGHT_KEY)-ads)<1e-4,"Zero I keeps a stationary command constant");
        CHECK(hotctl_apply("i_scale","2")&&hotctl_apply("i_cap","3"),"I can exceed the baseline");
        command(RIGHT_KEY);
        CHECK(command(RIGHT_KEY)>ads,"I adds to P after a sustained error");
        CHECK(hotctl_apply("p_scale","0")&&hotctl_apply("i_scale","0")&&hotctl_apply("d_scale","0.5"),
              "Derivative can run independently");
        reset_tick();arm_target(24,0);g_aim_enabled=true;
        CHECK(std::fabs(command(RIGHT_KEY))<1e-4,"First derivative reading only primes the filter");
        arm_target(16,0);
        CHECK(command(RIGHT_KEY)<0,"Derivative damps motion toward the aim point");
        {std::lock_guard<std::mutex> lk(g_target.mtx);++g_target.epoch;}
        CHECK(std::fabs(command(RIGHT_KEY))<1e-4,"Target change clears derivative history");
        CHECK(!hotctl_apply("d_scale","3.001")&&!hotctl_apply("hip_d_scale","1e300")&&
              !hotctl_apply("p_scale","0.5extra"),"Invalid PID hot values are rejected");
        g_p_scale=g_i_scale=g_hip_p_scale=g_hip_i_scale=g_integral_cap_scale=1;
        g_hip_response_scale=-1;g_d_scale=g_hip_d_scale=0;
        reset_tick();
    }
    std::cout << "[11] Persistent geometric target selection\n";
    {
        auto c=[](float x,int cl=1,int priority=0){return AimCandidate{x,0,16,20,x,0,.8f,cl,priority};};
        TargetLock lock;
        auto a=lock.select({c(-20),c(21)},0,true,150,KEEP_ALIVE_MS);
        CHECK(a.index==0&&a.reseed,"Initial nearest target is acquired");
        for(int i=1;i<=40;++i){
            auto s=lock.select({c(-20-(i%2)),c(19+(i%2))},i*20,true,150,KEEP_ALIVE_MS);
            CHECK(s.index==0&&!s.reseed,"Closer neighbour cannot steal a visible locked target");
        }
        auto missing=lock.select({c(19)},820,true,150,KEEP_ALIVE_MS);
        CHECK(missing.index<0,"Missing lock emits no target despite visible neighbour");
        auto recovery=lock.select({c(-20),c(19)},840,true,150,KEEP_ALIVE_MS);
        CHECK(recovery.index==0&&recovery.reseed,"Gap recovery requests fresh prediction state");
        lock.select({c(19)},860,true,150,KEEP_ALIVE_MS);
        auto expired=lock.select({c(19)},1060,true,150,KEEP_ALIVE_MS);
        CHECK(expired.index==0&&expired.reseed,"Expired identity permits clean acquisition");
        auto release=lock.select({c(-5),c(19)},1080,false,150,KEEP_ALIVE_MS);
        CHECK(release.index==0,"Release clears target preference");
        lock=TargetLock{};
        lock.select({c(40)},0,true,150,KEEP_ALIVE_MS,0,0);
        auto moved=lock.select({c(10),c(40)},20,true,150,KEEP_ALIVE_MS,30,0);
        CHECK(moved.index==0&&!moved.reseed,"Camera motion compensation preserves correspondence");
        auto boundary=lock.select({c(26)},40,true,150,KEEP_ALIVE_MS,30,0);
        CHECK(boundary.index<0,"Touching boxes are not evidence of a match");
        lock=TargetLock{};
        auto priority=lock.select({c(1,0,1),c(60,1,0)},0,true,150,KEEP_ALIVE_MS);
        CHECK(priority.index==1,"Initial class priority remains ahead of distance");
        CHECK(lock.select({c(60,0,1)},20,true,150,KEEP_ALIVE_MS).index<0,
              "A different body part does not impersonate the locked class");
        CHECK(lock.select({c(151)},240,true,150,KEEP_ALIVE_MS).index<0,"FOV exclusion remains enforced");
        lock=TargetLock{};
        auto shifted=lock.select({c(1),c(70)},0,true,15,KEEP_ALIVE_MS,0,0,0,0,0,70,0);
        CHECK(shifted.index==1,"The impact reference moves the acquisition circle");
        auto same=lock.select({c(70),c(45)},10,true,50,KEEP_ALIVE_MS,0,0,0,0,0,45,0);
        CHECK(same.index==0&&!same.reseed,"Reference motion does not change geometric lock identity");
    }
    {
        reset_tick();arm_target(0,0);
        g_recoil_reference.store({0,-120});
        {std::lock_guard<std::mutex> lk(g_target.mtx);g_target.source.pixels_per_unit=2;}
        int x=0,y=0;
        fire_tick(LEFT_KEY|RIGHT_KEY,x,y);
        CHECK(x==0&&y>0,"An upward impact offset corrects downward only through tracking");
        {std::lock_guard<std::mutex> lk(g_target.mtx);g_target.valid=false;}
        fire_tick(LEFT_KEY|RIGHT_KEY,x,y);
        CHECK(x==0&&y==0,"A recoil reference cannot move the mouse without a valid target");
        g_recoil_reference.store({});
        reset_tick();
    }
    std::cout << "[12] JPEG native-pixel crop and recovery\n";
    {
        cv::Mat image(720,1280,CV_8UC3);
        for(int y=0;y<image.rows;++y)for(int x=0;x<image.cols;++x)
            image.at<cv::Vec3b>(y,x)=cv::Vec3b(x%256,y%256,(x+y)%256);
        std::vector<unsigned char> encoded;
        CHECK(cv::imencode(".jpg",image,encoded,{cv::IMWRITE_JPEG_QUALITY,95}),"JPEG fixture encoded");
        JpegRoiDecoder decoder;cv::Mat full,cropped;
        CHECK(decoder.decode(encoded.data(),encoded.size(),1280,720,{0,0,1280,720},full),"Full JPEG fixture decodes");
        cv::Rect roi(323,43,634,633);
        CHECK(decoder.decode(encoded.data(),encoded.size(),1280,720,roi,cropped)&&
              cropped.cols==roi.width&&cropped.rows==roi.height,"MCU-unaligned crop keeps exact requested dimensions");
        if(!cropped.empty()&&!full.empty()){
            cv::Mat expected=full(roi);
            cv::Rect inner(2,2,roi.width-4,roi.height-4);
            CHECK(cv::norm(expected(inner),cropped(inner),cv::NORM_INF)<=1,
                  "ROI geometry and interior pixels agree with full decode");
        }
        const unsigned char bad[]={1,2,3,4};
        CHECK(!decoder.decode(bad,sizeof(bad),1280,720,roi,cropped),"Malformed JPEG is rejected without aborting process");
        CHECK(!decoder.decode(encoded.data(),encoded.size(),1920,1080,roi,cropped),"Unexpected source geometry rejected");
        CHECK(!decoder.decode(encoded.data(),encoded.size(),1280,720,{-1,0,640,640},cropped),"Out-of-bounds crop rejected");
        CHECK(decoder.decode(encoded.data(),encoded.size(),1280,720,roi,cropped),"Decoder recovers after rejected frames");
    }
    std::cout << "[13] Fixed source-pixel aim offset stays on the selected body part\n";
    {
        Detection head{100,100,20,20,.9f,1};
        CHECK(aim_point_y(head,50,3)==103,"Head aim moves three pixels downward");
        Detection large{512,512,100,100,.9f,1};
        CHECK(aim_point_y(large,50,3)==515,"Pixel shift is independent of detection and input size");
        Detection tiny{512,512,3,4,.9f,1};
        CHECK(aim_point_y(tiny,50,3)==514,"Tiny head stops at the detected head bottom");
        Detection body{100,100,100,100,.9f,0};
        CHECK(aim_point_y(body,80,0)==70,"Body percentage point remains unchanged");
        CHECK(aim_point_y(head,50,-100)==90,"Upward extreme is bounded by the same box");
    }
    std::cout << "[14] Tiny-head offset suppression and continuous size transition\n";
    {
        auto head=[](float height){return Detection{320,320,20,height,.9f,1};};
        CHECK(aim_point_y(head(6),50,3,12)==320,"Distant six-pixel head stays at center");
        CHECK(aim_point_y(head(12),50,3,12)==320,"Threshold equality suppresses the offset");
        CHECK(aim_point_y(head(18),50,3,12)==321.5f,"Medium head gets half offset");
        CHECK(aim_point_y(head(24),50,3,12)==323&&aim_point_y(head(40),50,3,12)==323,
              "Large heads retain the full three pixels");
        CHECK(std::fabs(aim_point_y(head(12.01f),50,3,12)-320)<.003f,
              "Threshold crossing does not cause a three-pixel jump");
        CHECK(aim_point_y(head(6),50,3,0)==323,"Omitted gate preserves legacy box-clamped behavior");
        CHECK(aim_point_y(head(18),80,0,12)==aim_point_y(head(18),80,0,0),
              "Zero-offset body target is unaffected by the gate");
    }
    std::cout << "[15] End-to-end row validation and ADS policy\n";
    {
        OutputLayout layout{6,300,false};float output[1800]={};
        for(bool ads:{false,true}){
            CHECK(targetClassAllowed(0,{1,0,3},{3},ads)&&targetClassAllowed(1,{1,0,3},{3},ads),"Enemy body/head eligible in both views");
            CHECK(targetClassAllowed(3,{1,0,3},{3},ads)==ads,"AI eligibility follows ADS hold");
            for(int cls:{2,4,5,6,7})CHECK(!targetClassAllowed(cls,{1,0,3},{3},ads),"Non-target classes remain excluded in both views");
        }
        float row[]={10,20,30,60,.8f,7};std::copy(row,row+6,output);
        Detection d;
        CHECK(decodeEndToEnd(output,layout,0,8,.35f,d)&&d.cx==20&&d.cy==40&&d.w==20&&d.h==40&&d.class_id==7,
              "End-to-end coordinates and eight-class ID decode exactly");
        for(float bad:{-1.0f,8.0f,1.5f,std::numeric_limits<float>::quiet_NaN()}){
            output[5]=bad;CHECK(!decodeEndToEnd(output,layout,0,8,.35f,d),"Invalid class ID rejected before integer conversion");
        }
        output[5]=1;output[4]=1.1f;
        CHECK(!decodeEndToEnd(output,layout,0,8,.35f,d),"Non-probability score rejected");
        output[4]=.8f;output[2]=5;
        CHECK(!decodeEndToEnd(output,layout,0,8,.35f,d),"Reversed rectangle rejected");
        g_hip_response_scale=.35f;g_hip_integral_cap_scale=0;g_hip_feedforward_scale=0;
        g_response_scale=.7f;g_integral_cap_scale=0;g_feedforward_scale=0;
        g_aim_mode=3;reset_tick();arm_target(20,0);g_aim_enabled=true;
        float hip=0,ads=0,y=0;
        control_apply_pad(120,LEFT_KEY,hip,y);
        reset_tick();arm_target(20,0);g_aim_enabled=true;
        control_apply_pad(120,RIGHT_KEY,ads,y);
        CHECK(std::fabs(hip/ads-.5f)<1e-4f,"Hip P response is half ADS at the same physical sensitivity");
        {std::lock_guard<std::mutex> lk(g_target.mtx);g_target.ads_only=true;}
        control_apply_pad(120,LEFT_KEY,hip,y);
        CHECK(hip==0&&y==0,"Releasing ADS blocks an ADS-only target on that control tick");
        control_apply_pad(120,RIGHT_KEY,ads,y);
        CHECK(ads>0,"ADS-only target remains usable while right button is held");
        EstimatorState est;
        estimator_step(est,std::chrono::steady_clock::now(),true,10,4,60,2,true,true);
        {std::lock_guard<std::mutex> lk(g_target.mtx);CHECK(g_target.ads_only,"Target eligibility publishes with estimator measurement");}
        g_hip_response_scale=g_hip_integral_cap_scale=g_hip_feedforward_scale=-1;
        g_response_scale=g_integral_cap_scale=g_feedforward_scale=1;
    }
    std::cout << "[16] Corroborated fast-target association\n";
    fast_target_cases([](bool ok,const char* message){CHECK(ok,message);});
    std::cout << "[17] Fresh-frame automatic fire and accepted button states\n";
    {
        EstimatorState state;FireDetection box;
        box.sequence=42;box.cx=5;box.cy=3;box.w=20;box.h=30;box.confidence=.9f;box.enemy=true;
        estimator_step(state,std::chrono::steady_clock::now(),true,5,3,78.2,2,true,false,&box);
        {std::lock_guard<std::mutex> lock(g_target.mtx);
         CHECK(g_target.valid&&g_target.fire.sequence==42&&g_target.fire.w==20,"Detection metadata publishes with the estimator target");
         CHECK(std::isfinite(g_target.fire.sigma_x)&&g_target.fire.sigma_x>=0,"Published geometric uncertainty is finite");}
        estimator_step(state,std::chrono::steady_clock::now(),false,0,0,78.2,2);
        {std::lock_guard<std::mutex> lock(g_target.mtx);
         CHECK(!g_target.valid&&g_target.fire.sequence==0,"Missing detections clear fire metadata in the same publication");}
    }
    auto_fire_cases([](bool ok,const char* message){CHECK(ok,message);});
    std::cout << "[reticle] Visual alignment and center fallback\n";
    {
        reset_tick();g_aim_enabled=true;g_aim_mode=2;
        constexpr float x=36,y=48;
        arm_target(x,y);
        {
            std::lock_guard<std::mutex> lock(g_target.mtx);
            g_target.fire.reticle_x=x;g_target.fire.reticle_y=y;
        }
        auto tick=[]{
            float dx=0,dy=0;
            control_apply_pad(120,RIGHT_KEY,dx,dy);
            return std::make_pair(dx,dy);
        };
        const auto aligned=tick();
        CHECK(aligned.first==0&&aligned.second==0,"No correction when the reticle aligns with the target");
        EstimatorState next;
        estimator_step(next,std::chrono::steady_clock::now(),true,x,y,60,2,true);
        const auto center=tick();
        CHECK(center.first>0&&center.second>0,"The next frame without a reticle uses the frame center");
    }
    std::cout << "[adaptive_beta] Camera-only X-axis catch-up without Y-axis crouch spike or PC jitter\n";
    {
        g_counts.clear();
        EstimatorState jitter_st, fast_st, pc_st, crouch_st, crouch_pc_st;
        auto t0 = std::chrono::steady_clock::now();
        // 1) Alternating ±1.5px jitter at 240fps must keep velocity near 0 (no boost).
        for (int i = 0; i < 40; ++i) {
            float x = (i & 1) ? 1.5f : -1.5f;
            estimator_step(jitter_st, shift_ms(t0, i * 4.167), true, x, 0.0f, 37.0f, 2.0f,
                           false, false, nullptr, {}, false, 0, true);
        }
        CHECK(std::fabs(jitter_st.fvx) < 0.05f && std::fabs(jitter_st.fast_in_x) < 1.0f,
              "Alternating small box jitter keeps baseline velocity calm");
        // 2) Camera mode (adaptive_velocity=true): fast X target converges faster than PC baseline
        //    without overshoot, and activates velocity_trusted for moving-target auto-fire.
        bool cam_trusted = false;
        for (int i = 0; i < 26; ++i) {
            float x = 0.8f * (i * 4.167f);
            estimator_step(fast_st, shift_ms(t0, i * 4.167), true, x, 0.0f, 37.0f, 3.0f,
                           false, false, nullptr, {}, false, 0, true);
            std::lock_guard<std::mutex> lk(g_target.mtx);
            cam_trusted = cam_trusted || g_target.fire.velocity_trusted;
        }
        // 3) PC mode (adaptive_velocity=false, default): keeps pure baseline beta & velocity_trusted=false.
        bool pc_trusted = false;
        for (int i = 0; i < 26; ++i) {
            float x = 0.8f * (i * 4.167f);
            estimator_step(pc_st, shift_ms(t0, i * 4.167), true, x, 0.0f, 37.0f, 3.0f);
            std::lock_guard<std::mutex> lk(g_target.mtx);
            pc_trusted = pc_trusted || g_target.fire.velocity_trusted;
        }
        CHECK(cam_trusted && !pc_trusted,
              "Camera mode enables moving-target velocity_trusted while PC mode stays false");
        CHECK(fast_st.fvx > pc_st.fvx * 1.30f && fast_st.fvx < 0.92f,
              "Camera mode accelerates X velocity cleanly without overshoot");
        CHECK(pc_st.fast_in_x == 0.0f,
              "PC mode stays strictly on baseline alpha-beta");
        // 4) Sudden vertical shift (crouch camera drop) must NOT boost Y velocity in camera mode.
        for (int i = 0; i < 20; ++i) {
            float y = -0.35f * (i * 4.167f);
            estimator_step(crouch_st, shift_ms(t0, i * 4.167), true, 0.0f, y, 37.0f, 2.0f,
                           false, false, nullptr, {}, false, 0, true);
            estimator_step(crouch_pc_st, shift_ms(t0, i * 4.167), true, 0.0f, y, 37.0f, 2.0f);
        }
        CHECK(crouch_st.fast_in_y == 0.0f && std::fabs(crouch_st.fvy - crouch_pc_st.fvy) < 1e-5f,
              "Y-axis stays on baseline beta during crouch camera drop (no vertical overshoot)");
        CHECK(bounded_lookahead(0.8f, 30.0f, true) == 0.0f && bounded_lookahead(0.8f, 30.0f, false) == 0.0f,
              "Blind extra horizontal lookahead is disabled for tactical stopping accuracy");
    }
    std::cout << "[auto_crouch] Pre-fire Mouse4 crouch lead, early approach, hold and instant disarm\n";
    {
        PreFireCrouch c;
        // 1) Disabled or disarmed never presses Mouse4.
        auto d = c.step(false, true, true, true, false, false, 100, 80, 200);
        CHECK(!d.press_crouch && !d.hold_fire, "Disabled crouch never presses Mouse4 or delays fire");
        d = c.step(true, false, true, true, false, false, 100, 80, 200);
        CHECK(!d.press_crouch && !d.hold_fire, "Disarmed state never presses Mouse4");
        // 2) Early approach starts crouching BEFORE alignment -> zero extra delay when aligned after lead_ms.
        d = c.step(true, true, true, false, false, false, 1000, 80, 200);
        CHECK(d.press_crouch && !d.hold_fire, "Approaching target presses Mouse4 early before firing");
        d = c.step(true, true, true, true, false, false, 1050, 80, 200);
        CHECK(d.press_crouch && d.hold_fire, "Shot before lead_ms elapses waits while Mouse4 stays held");
        d = c.step(true, true, true, true, false, false, 1080, 80, 200);
        CHECK(d.press_crouch && !d.hold_fire, "Shot fires immediately once lead_ms has elapsed since early crouch");
        // 3) Zero hold_ms releases crouch immediately when target disappears (post-kill).
        d = c.step(true, true, false, false, false, false, 1081, 80, 0);
        CHECK(!d.press_crouch && !d.hold_fire, "Zero hold_ms releases Mouse4 immediately once target disappears");
        // 3b) Nonzero hold_ms keeps crouch held during brief target drop, then releases cleanly.
        d = c.step(true, true, true, false, false, false, 1100, 80, 200);
        d = c.step(true, true, false, false, false, false, 1200, 80, 200);
        CHECK(d.press_crouch && !d.hold_fire, "Brief target gap stays crouched during optional hold_ms grace");
        d = c.step(true, true, false, false, false, false, 1300, 80, 200);
        CHECK(!d.press_crouch && !d.hold_fire, "Sustained target loss releases Mouse4 cleanly");
        // 4) Sudden on-crosshair peek presses Mouse4 first and delays shot for lead_ms.
        d = c.step(true, true, true, true, false, false, 2000, 80, 200);
        CHECK(d.press_crouch && d.hold_fire, "Sudden peek holds fire until crouch lead completes");
        // 5) Disarm releases Mouse4 immediately with zero hold_ms delay.
        d = c.step(true, false, false, false, false, false, 2010, 80, 200);
        CHECK(!d.press_crouch && !d.hold_fire, "Disarm releases Mouse4 immediately");
        // 6) Already physically holding Mouse4 avoids redundant fire delay.
        d = c.step(true, false, false, false, false, true, 3000, 80, 200);
        CHECK(!d.press_crouch && !d.hold_fire, "Physical crouch while disarmed tracks start timestamp");
        d = c.step(true, true, true, true, false, true, 3100, 80, 200);
        CHECK(d.press_crouch && !d.hold_fire, "Prior physical Mouse4 crouch satisfies lead_ms with zero delay");
    }
    std::cout << "[human_motion] Two-stage flick, organic arc, inertia coast-down and human click cadence\n";
    {
        HumanMotionShaper hm(42);
        float vx = 2.0f, vy = 0.0f;
        hm.shape(vx, vy, 90.0f, 0.0f, 3.0f, 3.0f, 1, 1.0f);
        CHECK(std::fabs(vx) < 0.05f && std::fabs(vy) < 0.05f,
              "Human motion suppresses robotic tick-1 velocity step during onset pause");
        float ox0 = 0.0f, oy0 = 0.0f;
        hm.aim_offset(ox0, oy0);
        CHECK(std::fabs(ox0) <= 7.0f && std::fabs(oy0) <= 3.0f,
              "Large flick seeds a bounded primary ballistic overshoot/undershoot bias");
        float max_perp = 0.0f, final_vx = 0.0f;
        bool bounded = true;
        for (int t = 0; t < 130; ++t) {
            vx = 2.0f; vy = 0.0f;
            hm.shape(vx, vy, 90.0f, 0.0f, 3.0f, 3.0f, 1, 1.0f);
            if (std::fabs(vx) > 3.0f + 1e-5f || std::fabs(vy) > 3.0f + 1e-5f) bounded = false;
            max_perp = std::max(max_perp, std::fabs(vy));
            final_vx = vx;
        }
        CHECK(bounded, "Shaped synthetic velocities stay strictly inside speed limits");
        CHECK(final_vx > 1.5f && max_perp > 0.04f && max_perp < 0.55f,
              "Human motion ramps cleanly with an organic wrist-pivot arc mid-flick");
        // Approaching close to target decays primary bias & tapers perpendicular arc cleanly.
        float close_perp = 0.0f;
        for (int t = 0; t < 120; ++t) {
            vx = 0.25f; vy = 0.0f;
            hm.shape(vx, vy, 2.0f, 0.0f, 3.0f, 3.0f, 1, 1.0f);
            close_perp = std::fabs(vy);
        }
        CHECK(close_perp < 0.05f, "Perpendicular arc tapers cleanly near target for headshot accuracy");
        float ox = 0.0f, oy = 0.0f;
        hm.aim_offset(ox, oy);
        CHECK(std::fabs(ox) <= 1.4f && std::fabs(oy) <= 1.2f,
              "Primary flick bias decays into tight head-region micro-breathing");
        // Smooth post-target deceleration follow-through (coast-down <= 18ms)
        vx = 1.8f; vy = 0.0f;
        for (int t = 0; t < 60; ++t) { vx = 1.8f; vy = 0.0f; hm.shape(vx, vy, 60.0f, 0.0f, 3.0f, 3.0f, 1, 1.0f); }
        // Zero-phase-lag braking check: once tracking is active, braking to 0 responds immediately without lag overshoot.
        vx = 0.0f; vy = 0.0f;
        hm.shape(vx, vy, 0.5f, 0.0f, 3.0f, 3.0f, 1, 1.0f);
        CHECK(std::fabs(vx) < 0.08f, "Zero-phase-lag braking stops immediately at target without phase-lag overshoot");
        for (int t = 0; t < 20; ++t) { vx = 1.8f; vy = 0.0f; hm.shape(vx, vy, 60.0f, 0.0f, 3.0f, 3.0f, 1, 1.0f); }
        float cvx = 0.0f, cvy = 0.0f;
        const bool coast1 = hm.coast(cvx, cvy, 3.0f, 3.0f, 1.0f);
        CHECK(coast1 && cvx > 0.5f && cvx < 2.2f, "Target loss triggers smooth inertia follow-through instead of 1ms brick-wall stop");
        bool still_coasting = true;
        for (int t = 0; t < 25; ++t) still_coasting = hm.coast(cvx, cvy, 3.0f, 3.0f, 1.0f);
        CHECK(!still_coasting && cvx == 0.0f && cvy == 0.0f, "Coast-down tail terminates cleanly within 18ms");
        // Reset clears engagement cleanly
        hm.reset();
        hm.aim_offset(ox, oy);
        CHECK(ox == 0.0f && oy == 0.0f, "Reset clears engagement state cleanly");
        // Verify control_apply respects g_human_motion_enabled toggle cleanly.
        g_human_motion_enabled.store(true);
        reset_tick();
        arm_target(80.0f, 0.0f);
        g_aim_enabled = true;
        uint8_t rpt[HID_REPORT_LEN] = {};
        rpt[1] = RIGHT_KEY;
        control_apply(240, rpt, 0, 0, false);
        const int16_t tick1_dx = (int16_t)(rpt[3] | (rpt[4] << 8));
        CHECK(std::abs(tick1_dx) <= 1, "Enabled human_motion avoids abrupt tick-1 count jump in control_apply");
        g_human_motion_enabled.store(false);
        // Verify FireBurst human click hold duration (35–72ms) vs default 17ms
        FireBurst fb_std(7), fb_hum(7);
        int std_hold = 0, hum_hold = 0;
        bool acc_s = false, acc_h = false;
        for (int ms = 0; ms < 100; ++ms) {
            bool ps = fb_std.step(true, false, acc_s, ms, 114, 400, 1, 1, false);
            if (ps) ++std_hold;
            acc_s = ps;
            bool ph = fb_hum.step(true, false, acc_h, ms, 114, 400, 1, 1, true);
            if (ph) ++hum_hold;
            acc_h = ph;
        }
        CHECK(std_hold >= 16 && std_hold <= 19, "Standard FireBurst preserves exact 17ms click duration");
        CHECK(hum_hold >= 34 && hum_hold <= 80, "Human cadence FireBurst uses realistic right-skewed 34-78ms click hold");
        // Verify C1 physical handoff: riding user's active physical motion reduces onset delay
        HumanMotionShaper hm_hand(99);
        for (int t = 0; t < 25; ++t) hm_hand.observe_physical(1.2f, 0.0f, 1.0f);
        vx = 2.0f; vy = 0.0f;
        hm_hand.shape(vx, vy, 80.0f, 0.0f, 3.0f, 3.0f, 1, 1.0f);
        CHECK(vx > 0.3f, "C1 physical handoff preserves existing hand momentum on aligned engagement");
        // Verify click-onset finger micro-dip is gentle and bounded
        HumanMotionShaper hm_dip(11);
        for (int t = 0; t < 50; ++t) { vx = 0.0f; vy = 0.0f; hm_dip.shape(vx, vy, 1.0f, 0.0f, 3.0f, 3.0f, 1, 1.0f); }
        hm_dip.notify_click();
        float dip_sum_y = 0.0f;
        for (int t = 0; t < 30; ++t) {
            vx = 0.0f; vy = 0.0f;
            hm_dip.shape(vx, vy, 1.0f, 0.0f, 3.0f, 3.0f, 1, 1.0f);
            dip_sum_y += vy;
        }
        CHECK(dip_sum_y > 0.35f && dip_sum_y < 1.8f, "Click-onset finger micro-dip stays subtle and inside head region");
        // Verify organic quantization conserves total displacement with zero drift
        HumanMotionShaper hm_q(21);
        float rx = 0.0f, ry = 0.0f;
        int total_x = 0;
        for (int t = 0; t < 400; ++t) {
            rx += 0.37f;
            int sx = 0, sy = 0;
            hm_q.quantize(rx, ry, sx, sy);
            total_x += sx;
        }
        CHECK(std::fabs((total_x + rx) - 400.0f * 0.37f) < 1e-2f,
              "Organic wandering quantization conserves exact cumulative displacement");
    }
    std::cout << "[spray_body] Consecutive-shot threshold, instant release reset, and X-preserving Y snap\n";
    {
        SprayBodyMode sb;
        // 100 ms per shot (600 RPM), threshold 4 shots:
        // t=0 (shot 1), t=100 (shot 2), t=299 (shot 3) -> inactive; t=300 (shot 4) -> active.
        CHECK(!sb.step(true, true, true, 1000.0, 100.0, 4), "Shot 1 stays on primary aim point");
        CHECK(!sb.step(true, true, true, 1100.0, 100.0, 4), "Shot 2 stays on primary aim point");
        CHECK(!sb.step(true, true, true, 1299.0, 100.0, 4), "Shot 3 stays on primary aim point");
        CHECK(sb.step(true, true, true, 1300.0, 100.0, 4), "Shot 4 switches to body center");
        CHECK(sb.step(true, true, true, 1750.0, 100.0, 4), "Continued spray remains on body center");
        CHECK(!sb.step(true, true, false, 1751.0, 100.0, 4), "Releasing trigger immediately exits spray mode");
        CHECK(!sb.step(true, true, true, 1752.0, 100.0, 4), "New burst restarts shot counter at 1");
        CHECK(sb.step(true, true, true, 2052.0, 100.0, 4), "New burst re-activates at shot 4");
        CHECK(!sb.step(true, false, true, 2053.0, 100.0, 4), "Disarmed/passthrough immediately clears spray mode");
        CHECK(!sb.step(false, true, true, 2500.0, 100.0, 4), "Disabled mode never activates");
        // Vertical aim-point reset snaps fy to body center (>100px jump) while preserving horizontal velocity fvx.
        g_counts.clear();
        EstimatorState st;
        auto t0 = std::chrono::steady_clock::now();
        for (int i = 0; i < 20; ++i) {
            estimator_step(st, shift_ms(t0, i * 5.0), true, 0.4f * (i * 5.0f), -40.0f, 35.0f, 3.0f);
        }
        const float vx_before = st.fvx;
        estimator_step(st, shift_ms(t0, 20 * 5.0), true, 0.4f * (20 * 5.0f), 85.0f, 35.0f, 3.0f,
                       false, false, nullptr, {}, false, 0, false, true);
        CHECK(vx_before > 0.1f && std::fabs(st.fvx - vx_before) < 0.05f,
              "Vertical aim-point switch preserves horizontal velocity without tripping jump gate");
        CHECK(std::fabs(st.fy - 85.0f) < 1e-3f && std::fabs(st.fvy) < 1e-5f,
              "Vertical aim-point switch snaps fy cleanly to body center with zero vertical velocity spike");
    }
    std::cout << (g_fail ? "FAILED\n" : "ALL PASS\n");
    return g_fail ? 1 : 0;
}
