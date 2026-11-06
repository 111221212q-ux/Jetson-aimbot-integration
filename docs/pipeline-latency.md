# Nano 采集链路优化记录

2026-11-04，Delta v4 FP16、640×640 中心裁剪。已部署异步局部 JPEG 解码，默认继续使用1920×1080、50FPS。检测输入是采集源的原像素中心区域，没有拉伸或缩小。桌面2560×1440与采集卡交付的1080p是两回事。

## 实机比较

同一设备动态调频、同一模型和配置，完整程序按旧/新/旧/新顺序各运行250帧；去掉前30帧后统计。测试使用SIM输出，独占相机，不发送鼠标位移。

| 指标 | 原整帧解码 | 异步局部解码 |
|---|---:|---:|
| 检测链帧率，两轮 | 50.011 / 50.020 | 50.012 / 50.011 |
| 程序CPU用量，等效逻辑核 | 0.965 / 0.943 | 0.756 / 0.755 |
| 取到画面后的处理P50 | 11.80 / 11.73ms | 11.53 / 11.55ms |
| 上述处理P95 | 11.90 / 11.82ms | 11.61 / 11.65ms |
| 独立解码线程耗时P50 | 已含在VideoCapture读取中 | 9.69 / 9.70ms |
| 解码完成到消费者取帧P50 / P95 | 未单独测量 | 0.025～0.029 / 0.035～0.036ms |
| 预热后被覆盖的完成帧 | 不适用 | 两轮均0 |

CPU总用量约下降21%，持续输入帧率没有降低。解码与推理并行，表中的解码时间不能直接加到每帧周期上；新的处理时间也不包含解码，不能仅凭11.8→11.5ms宣称整条链路的收益。

另一个独立GStreamer后端基准按整帧/局部/整帧/局部顺序，各统计150帧：

| 口径 | 原整帧解码 | 局部解码 |
|---|---:|---:|
| 源pad收到压缩帧→画面可用P50 | 13.71 / 13.69ms | 11.11 / 11.02ms |
| PTS帧龄P50 | 31.30 / 31.27ms | 28.57 / 28.55ms |
| PTS帧龄P95 | 32.00 / 31.92ms | 28.95 / 28.94ms |
| CPU用量，等效逻辑核 | 0.692 / 0.685 | 0.477 / 0.479 |

这表明采集后的软件路径约缩短2.7ms。PTS帧龄是管线时钟减画面时间戳，不是游戏呈现到鼠标响应的物理端到端延迟。本轮没有新的实体闭环标定，控制配置保守保留估计75ms；没有用上述差值伪造新的延迟标定结果。

## 实现和失败处理

`capture.mjpeg_roi=true` 或 `--mjpeg-roi` 启用该路径。仅作用于实时MJPG、crop、无预览且无数据采集时；预览、保存整图、letterbox和离线视频保留原后端。CS配置默认不启用。

`src/core/jpeg_roi.h` 调用libjpeg-turbo的 `jpeg_crop_scanline` / `jpeg_skip_scanlines`，减少ROI之外的反变换与颜色转换工作。保持1:1尺寸；MCU不对齐时裁掉多解码的边缘。部分JPEG熵解析仍无法跳过，不能按像素面积比例估算性能。原程序本就只上传640×640到GPU，本轮收益不来自减少1080p的GPU上传。

`src/io/jpeg_reader.h` 单独读取、解码，发布一个最新完成画面，消费者持有独立存储；不会积攒FIFO。读超时1秒、打开超时3秒，连续超过30次错误回退整帧MJPG。超过200ms的完成帧拒绝交付，退出先停止并等待线程，再释放设备。鼠标独立读取与热插拔路径未改动。

慢消费者验证：60次读取、每次睡50ms，覆盖90帧，最大完成帧排队约20.9ms，退出约25ms；保留的旧Mat没有被后续解码覆盖。错误输入格式会报告失败。控制测试另覆盖损坏JPEG、错误尺寸、越界裁剪、MCU不对齐和错误后恢复。带ROI开关采集60帧，保存的两张JPEG仍是1920×1080。

## 同图识别回归

同一100张已保存的靶场JPEG，分别经原GStreamer整帧解码和局部解码，再把中心640×640以无损FFV1保存并执行同一引擎：两边均80帧有检测、共253框。2帧框数量不同，总数一致。原结果置信度≥0.5的240框全部有同类别IoU≥0.8匹配，其中234框IoU≥0.9，最低IoU0.836；匹配框最低置信度0.480。

两种JPEG颜色转换存在小差异：像素绝对误差均值0.226/255，最大37。该检查不证明像素逐位一致，也不证明识别准确率提高。没有标注真值，无法由检测帧数推断召回率；小框仍有坐标/置信度变化，实际游戏辅助效果待之后试用。

## 帧率限制及排除的方案

实测1080p50→720p60→1080p50，720p得到60.030FPS，150个唯一PTS、帧间隔16.658ms。当前卡没有1440p模式，1080p MJPG模式上限50FPS；保留1080p细节。720p60可用但会损失远距离像素信息，未作为默认部署。提高同分辨率的新画面帧率需要支持更高模式的采集链，额外空转GPU不能产生新画面。

本机已经使用TensorRT FP16、CUDA预处理、异步CUDA复制及固定页输出内存。短测纯引擎吞吐约226次/秒（含搬运）或269次/秒（不含搬运且基准启用CUDA Graph），不等于游戏输入帧率。当前应用没有启用CUDA Graph；在50FPS输入上，JPEG路径有已验证收益，未因基准吞吐更高而改写推理执行方式。

已试过的NVIDIA `nvjpegdec` NVMM/系统内存路径（含mjpegdecode不同设置）在12秒窗口中仅产出15～25个预热后画面并反复初始化，未部署。CPU提前裁剪和直接BGR协商没有稳定延迟收益；串行局部解码会降到约48FPS，也已排除。未锁CPU/GPU最高频或更改电源模式。

## 复现与回退

设备原始数据：`build/roi-app/summary.json`、`build/capture-roi/summary.json`、`build/capture-60fps/summary.json`、`build/jpeg-regression/summary.json`、`build/jpeg-reader-probe.log`。本地副本在 `build/pipeline-latency/`。执行实时相机测试前必须暂停当前服务，测试结束恢复；不要与运行中的服务争用相机。设备上的 `build/benchmark-live-app.sh`、`build/benchmark-capture.sh`、`build/probe-reader.sh` 都有EXIT恢复服务处理，曾通过有时限的systemd临时单元调用。

```bash
# 可复现的基准源码；相机独占要求见上文
python3 scripts/benchmark_live_app.py --binary build/latency-stage/aimbot --output build/roi-app/summary.json
python3 scripts/benchmark_capture.py --cases cpu-full,turbo-roi,cpu-full,turbo-roi --output build/capture-roi/summary.json
python3 scripts/test/compare_jpeg_predictions.py build/jpeg-regression
```

GStreamer局部解码基准的辅助库构建：

```bash
g++ -O3 -std=c++17 -fPIC -shared -Isrc $(pkg-config --cflags opencv4) \
  scripts/test/jpeg_roi_bench_wrapper.cpp -o build/libjpeg-roi-bench.so \
  $(pkg-config --libs-only-L opencv4) -lopencv_core -ljpeg
```

其他原生复现源码为 `scripts/test/jpeg_roi_bench.cpp`、`jpeg_roi_regression.cpp`、`jpeg_reader_probe.cpp`，使用OpenCV core/videoio和libjpeg构建。推理回放使用640×640无损视频、SIM模式、相同Delta profile/引擎；不得向USB发送回放位移。

同图回归的输入目录保存100张按 `frame-000.jpg`～`frame-099.jpg` 排序的原始1080p JPEG。生成无损ROI视频和推理记录：

```bash
g++ -O3 -std=c++17 -Isrc $(pkg-config --cflags opencv4) \
  scripts/test/jpeg_roi_regression.cpp -o build/jpeg-roi-regression \
  $(pkg-config --libs-only-L opencv4) -lopencv_videoio -lopencv_core -ljpeg -pthread
build/jpeg-roi-regression build/jpeg-regression/input build/jpeg-regression
for name in baseline partial; do
  bin/aimbot -M sim -m engine/delta-force-c3baf0626e2160d3.engine \
    -c 1,0 --target-offsets 50,80 --expected-classes 2 --preprocess crop \
    -t .35 -y 50 -r 150 -l 75 -f 50 -x 2000 -k any -v n -a y \
    --spd 194,191 --ads-spd 194,191 \
    --response .7 --i-cap .1 --ff-scale .25 --capture-size 640x640 \
    --video "build/jpeg-regression/$name.mkv" --max-frames 100 \
    --telemetry "build/jpeg-regression/$name"
done
python3 scripts/test/compare_jpeg_predictions.py build/jpeg-regression
```

旧二进制和配置成对保存在Nano的 `build/pre-roi/{aimbot,delta-force.json}`。仅关闭新后端可将 `profiles/delta-force.json` 的 `capture.mjpeg_roi` 改成false，再重启 `jetson-aimbot-passthrough.service`；完整回退可恢复该备份对。先前控制配置备份另存 `build/pre-calculated/`。当前服务为临时服务，未配置开机自启。

部署后已观察连续分钟日志49/50FPS，进程CPU约77%（一个逻辑核为100%），服务无自动重启，已接入Razer鼠标；USB网络仍为192.168.55.1、UDC保持3550000.usb。短时系统样本GPU49%～56%、内存约3258/7620MB、温度约49.8℃、板级功率约6.35～6.46W（`build/post-roi-load.log`）。这些是静止输入时的运行检查，不能代替用户实战测试。

夜间连续运行从02:52:43至07:31:11，835582帧、平均50.01FPS。278条分钟记录有277条50FPS、首条49FPS；没有自动重启或解码回退。停止时HID接收16500312份报告，待发送X/Y均为0。大部分时间输入静止，检测/选中数量不用于评价模型效果。日志为 `build/roi-long-run.log`。

07:31完成最终构建部署，`bin/aimbot` 与 `build/final-roi-stage/aimbot` SHA256均为 `3402c03f3884a608f9f13d08a498a1e659b6de2ebabce3d924b0db9b87aa4c80`。完整构建的三组设备测试和12项配置测试通过（`build/final-roi-build.log`、`build/final-roi-profile-tests.log`）。该构建从 `/tmp` 用绝对路径完成100帧SIM离线回放、80帧有检测并正常退出（`build/final-roi-portable.log`）；离线回放与实时程序共享GPU，不将其吞吐作为输入帧率。两次构建使用相同源码与选项，设备/本地的解码、采集、入口和配置启动器文件哈希核对一致。

接口依据：[libjpeg-turbo 2.1文档](https://raw.githubusercontent.com/libjpeg-turbo/libjpeg-turbo/2.1.x/libjpeg.txt)、[OpenCV 4.10 GStreamer后端](https://raw.githubusercontent.com/opencv/opencv/4.10.0/modules/videoio/src/cap_gstreamer.cpp)、[NVIDIA Jetson加速GStreamer](https://docs.nvidia.com/jetson/archives/r36.3/DeveloperGuide/SD/Multimedia/AcceleratedGstreamer.html)。以上性能数据来自本机实测，并非文档推断。
