# 电脑抓屏直传Nano的可行性研究

实机试验首选：Windows Graphics Capture直接抓游戏窗口 → GPU裁剪 → RTX 4070 SUPER的NVENC H.264编码 → USB直连网络的TCP/MPEG-TS → Nano的NVDEC硬件解码。两组12秒样本约127.5/129.2FPS，编码前像素各不相同，两端帧数一致。网络视频尚未接入TensorRT识别控制；方法比较、UDP丢包及完整延迟限制见[抓屏直传试验](pc-capture-trial.md)。下面保留基础能力、画面几何和集成设计。

## 本机证据

2026-11-04读取和短测，没有切换当前视频源或修改游戏配置。

| 项目 | 观测 |
|---|---|
| Windows主屏 | 2560×1440、165Hz |
| GPU | RTX 4070 SUPER，驱动617.42；读取瞬间GPU30%、编码器3%，不代表游戏峰值 |
| 直连地址 | PC 192.168.55.100 → Nano 192.168.55.1 |
| USB模式 | Nano UDC报告high-speed；Windows NCM显示426Mbps协商值 |
| PC到Nano TCP吞吐 | 单轮5.01秒，193,069,056字节，308.32Mbps应用吞吐 |
| 小包往返 | 50次，中位0.513ms、P95 0.645ms、最大0.677ms；不是视频延迟或单向时延 |
| PC编码 | 现有FFmpeg的h264_nvenc成功编码240帧640×640、120FPS标记的合成灰色视频，无B帧、关闭lookahead |
| Nano解码 | 上述短片经h264parse、nvv4l2decoder disable-dpb=true num-extra-surfaces=0、nvvidconv转BGRx，成功EOS退出 |
| Nano接收组件 | udpsrc、rtph264depay、h264parse、nvv4l2decoder、nvvidconv、videoconvert、appsink均存在 |

编码/解码短片证明接口和格式兼容。合成灰色视频极易压缩，文件离线解码也没有实时网络负载；不能把它们当成动态游戏120FPS、编码延迟或端到端性能证据。网络测试没有检查UDP丢包与拥塞后的抖动。

本地原始材料：`build/pc-capture-study/link-results.json`、`test_link.py`、`nvenc-test.log`、`nvenc-test.mp4`。网络探针仅监听Nano的USB私网地址，完成两项测试后退出。

## 传输方式

| 方式 | 取舍 | 判断 |
|---|---|---|
| 未压缩BGR | 640×640×3×60×8=589.8Mbps；120FPS为1179.6Mbps，尚未计封包 | 超过当前308Mbps实测，不采用 |
| ROI MJPEG | 各帧独立，易恢复；PC压缩和Nano JPEG解码的动态画面成本需测 | 对照方案 |
| H.264 / RTP / UDP | 两端硬件编解码、带宽较低；需要正确处理参考帧和断流 | 首选 |
| 常规RTSP/OBS播放接收 | 可方便搭建，但默认播放、探测和抖动缓冲可能积累延迟 | 不使用默认缓冲作为低延迟基线 |

现有USB网络无需新增网线即可试验。压缩视频可先以12Mbps试测640ROI，此值是带宽/画质实验起点，不是识别画质结论；测远处小目标后再选择码率。

## 画面几何必须明确

当前链路将2K桌面交付为1920×1080，再取中心640×640。若保持16:9等比转换，这块区域对应2K桌面约853.3×853.3像素。

直接取2K中心640×640可以保留原像素，坐标为左上(960,400)，不缩放、不拉伸，但其水平和垂直覆盖宽度均只有目前约75%。同一目标会更大；像素位移/鼠标计数也约变为当前的4/3。不能原样照搬现有灵敏度、像素下移阈值和FOV解释。

为了先公平比较传输延迟，建议使用兼容几何：PC GPU等比将2560×1440变为1920×1080，取其中心640×640后发送。等效优化可在PC先裁约854×854，再等比变为640×640，但偶数边界舍入和采样像素会略有差异，需要同图对照。原像素中心裁剪另设明确选项，遵从用户不缩小画面的选择；切换时同步显示实际覆盖区域及像素尺度。

完整2K传输可作为需要预览或更广画面时的模式。对目前640输入模型，提前裁剪能减少编码、传输和解码工作；扩大传输尺寸本身不会扩大模型最终看到的640原像素范围。

## 编解码与排队

Windows首选FFmpeg gfxcapture按游戏进程选窗口，输出D3D11 GPU帧并在GPU上裁剪。ddagrab作为桌面采集对照，可指定output_idx、video_size和offset_x/y；关闭硬件鼠标光标叠加。实际显示器索引必须枚举确认，不能因主屏就假定为0。切屏、休眠、分辨率变化、独占全屏及HDR需检查画面正确性和捕获恢复。[FFmpeg源文档](https://github.com/FFmpeg/FFmpeg/blob/master/doc/filters.texi)、[微软Desktop Duplication说明](https://learn.microsoft.com/en-us/windows/win32/direct3ddxgi/desktop-dup-api)。

本机SteelSeries附带FFmpeg支持NVENC，但裁掉了ddagrab、UDP/RTP传输等组件。独立便携FFmpeg9.0.2已经通过WGC/NVENC/TCP试验；第三方软件自带文件保留。

NVENC初始配置采用ultra-low-latency、无B帧、lookahead=0、输出delay=0；CBR配约一帧VBV（12Mbps/120FPS=100kbit，60FPS为200kbit）。画质和游戏帧时间影响按实际场景选择preset。无B帧配合Nano的disable-dpb；它在本机短片测试中可用。[NVENC指南](https://docs.nvidia.com/video-technologies/video-codec-sdk/13.0/nvenc-video-encoder-api-prog-guide/index.html)、[Jetson解码说明](https://docs.nvidia.com/jetson/archives/r36.4.4/DeveloperGuide/SD/Multimedia/AcceleratedGstreamer.html)。

接收侧需限制抖动缓冲；GStreamer rtpjitterbuffer默认200ms，不能照搬。先对0ms及少量缓冲实测丢包/抖动，再选择最小稳定值。无显示同步，解码后的输出只保留最新完成帧，推理慢时覆盖旧帧。H.264参考帧必须继续正确解码，不能在解码前任意丢弃P帧来清空队列。丢包后丢弃损坏画面、请求/等待关键帧，发送端周期携带参数集并支持恢复。[GStreamer抖动缓冲文档](https://gstreamer.freedesktop.org/documentation/rtpmanager/rtpjitterbuffer.html)。

帧应携带序号和抓屏时间；PC与Nano不共用时钟，要先建立时钟映射及误差界限。分别记录抓屏、编码完成、收包/解码完成、推理开始/结束。RTP PTS或接收时刻不能未经转换就当作真实抓屏时刻，重复帧也不能伪装成新画面。断流或超龄帧应停止发布有效观测。

## 接入和验证顺序

1. 独立发送/接收程序先做预览和记录，确认实际游戏画面、裁剪、颜色与唯一帧。保留现有采集器作为比较基线。
2. 对60/120FPS各测试动态场景，测实际唯一采集帧、编码/解码帧率、丢包、帧龄P50/P95、CPU/GPU/NVENC/NVDEC占用和游戏帧时间。以当前同一场景反复A/B比较。
3. 加入独立网络视频输入，保持模型/控制算法不变。当前`CaptureOptions`和JSON仅支持相机或离线视频；`--video`使用CAP_FFMPEG，不能直接保证指定NVDEC和最新帧策略。需要显式来源、分辨率/裁剪元数据、超时和网络输入后端，并在控制台显示来源及状态。
4. 用同图检测和SIM输出检查坐标、尺寸、陈旧帧、断线重连。模型回放不能驱动鼠标。再启用实机链路，按新的画面尺度和真实延迟核对参数。

当前YOLO26m640的既有纯引擎记录约16.0ms/次（62.5次/秒），尚有预处理等开销。120FPS抓屏可减少等待和帧龄，但不保证120FPS推理；60FPS完整检测也须测。参见`docs/yolo26-deployment.md`。实际速度和温度收益由上述全链路测试确定，不能从硬件编码器空闲率推算。

研究状态：网络、真实桌面/游戏窗口抓屏和TCP实时硬解码已验证；RTP样本有丢包。检测接入、物理端到端时延及持续实战表现尚未测量，当前识别采集源仍为原采集卡。
