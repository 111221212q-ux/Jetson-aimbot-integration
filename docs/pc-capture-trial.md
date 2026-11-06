# 游戏窗口抓屏直传试验

推荐使用Windows Graphics Capture（WGC）直接选定游戏进程窗口，通过RTX 4070 SUPER的NVENC编码H.264，走现有192.168.55.x USB网络，以TCP/MPEG-TS送到Nano硬件解码。独立视频链已通过两组12秒短测；识别程序仍使用原采集卡，网络视频尚未接入模型和鼠标控制。

## 测量结果

2026-11-04，本机2K165Hz主屏，游戏窗口2560×1440，取中心原像素640×640；左/右各裁960，上/下各裁400。没有缩放。WGC最大采集帧率设165，保留来源时间戳，不使用fps转换或补帧。编码前同时下载ROI并计算逐帧原始像素CRC32，以排除仅凭编码输出数量判断新画面。

| 指标 | 样本A | 样本B |
|---|---:|---:|
| 来源时间窗口 | 12秒 | 12秒 |
| 抓屏并编码帧数 | 1530 | 1550 |
| 来源时间内平均帧率 | 127.50 | 129.17 |
| 编码前不同原始像素CRC32 | 1530 | 1550 |
| Nano收到并解码帧数 | 1530 | 1550 |
| Nano不同PTS数量 | 1530 | 1550 |
| Nano相邻采样画面变化次数 | 1529 | 1549 |
| 解析后→硬解码并转BGRx，中位 | 6.84ms | 6.83ms |
| 同口径P95 | 7.26ms | 7.18ms |
| 解码错误 | 0 | 0 |

样本B的发送日志无时间戳或错误警告。MPEG-TS时间基为90kHz；WGC突发交付的相邻时间戳若落入同一传输刻度，编码分支将间距补到至少一个刻度。原始像素/时间戳校验分支保持来源数据，该处理不插帧、不等待发包，也不能替代实际抓屏时刻的跨机映射。

接收脚本按第一/最后一帧的到达时间计算得到130.9/132.2FPS，包含启动后的集中交付效应，不能把这个数当成持续抓屏能力。报告采用PC的12秒来源窗口及双方相同帧数。双路原始像素CRC校验额外增加CPU下载工作，不是最终发送器的必要开销。

约6.8ms仅是Nano的H.264解析输出到硬解码/颜色转换完成，不含电脑抓屏、编码、网络、解复用及模型推理；不是端到端延迟。上述是有限窗口的游戏应用画面样本，不能证明所有实战场景均保持此帧率、识别准确率提高或TCP在拥塞/重传时仍低延迟。

## 方法选择

WGC按`DeltaForceClient-Win64-Shipping.exe`选窗口，避免桌面抓屏在用户切回聊天界面时把聊天内容作为检测画面。抓取时已检查游戏窗口截图为2560×1440。窗口不存在时应报错，后续正式接入还需处理最小化、关闭、重开、画面超龄和尺寸变化；游戏后台渲染帧率也可能下降。

本机FFmpeg7.1的常规ddagrab配置在60/120上限时仅得到约58～61FPS，去编码后约74FPS。原生DXGI探针可获得更多非零不同LastPresentTime的桌面更新，且高频读取对照可超过100FPS，说明不能把常规命令的60帧当成DXGI硬件上限。高频读取加fps过滤的120FPS输出会在静止场景复制画面；原始像素试验曾得到960帧仅1种CRC，故该输出帧率不作为新画面能力证据。

RTP/UDP试验在本机USB链路出现序列缺口，10ms抖动缓冲样本仍缺73个RTP包。该样本PC发送1104帧，Nano解码1014帧，不能作为稳定方案。TCP/MPEG-TS短测的两端帧数一致，所以作为现阶段试验基线。正式部署仍须测拥塞后的尾延迟和丢旧帧策略，不能因TCP可靠就假定不会排队。

## 工具和复现

独立便携FFmpeg9.0.2来自[FFmpeg下载页列出的Windows构建方Gyan](https://ffmpeg.org/download.html)。归档与构建方发布SHA256一致：`4705843ccaaf54257c16ad90f3e952ece33c17df964ecf7bfdbb0f49c7171077`。路径为本地`build/tools/ffmpeg-trial/extracted/ffmpeg-9.0.2-essentials_build/bin/ffmpeg.exe`；没有替换第三方软件自带FFmpeg或改系统PATH。

功能依据：[FFmpeg gfxcapture文档](https://github.com/FFmpeg/FFmpeg/blob/master/doc/filters.texi)、[微软窗口捕获说明](https://learn.microsoft.com/en-us/windows/uwp/audio-video-camera/screen-capture)、[Jetson硬解码说明](https://docs.nvidia.com/jetson/archives/r36.4.4/DeveloperGuide/SD/Multimedia/AcceleratedGstreamer.html)。

本地脚本和证据：

- `build/pc-capture-study/wgc_trial.py`：12秒有界游戏窗口抓屏、原始CRC及NVENC/TCP发送。
- `build/pc-capture-study/receive_trial.py`：Nano临时接收器，仅预览采样/记录，不发布目标或输出鼠标。
- `build/pc-capture-study/wgc-game-165*.json/.framehash/.log`：发送数量、原始像素和运行日志。
- `build/pc-capture-study/wgc165*/summary.json`：Nano接收/解码统计。

在Nano开启有界接收器，再在本机运行发送器：

```bash
# Nano。先将receive_trial.py复制到该临时路径。
python3 /tmp/pc-capture-receive-trial.py --transport tcp --port 18802 --seconds 35 --output /tmp/pc-capture-wgc-check
```

```powershell
# Windows项目目录；需要游戏进程已打开。
python build/pc-capture-study/wgc_trial.py --name wgc-check
```

接收器只监听192.168.55.1:18802，完成或超时后关闭。发送结束亦关闭连接。实际长时接入需将PC抓屏时间戳与Nano时钟建立映射，并重新验证像素尺度、帧龄和真实闭环延迟；640原像素ROI在2K上的覆盖宽度约为原1080p采集方案的75%。当前模型的50FPS识别链没有因本试验自动变为120FPS。
