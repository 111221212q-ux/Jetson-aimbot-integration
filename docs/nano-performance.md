# Nano 运行性能

当前Delta默认为640原像素模型、辅助圈半径300，头部最大下移5源像素并按头框尺寸抑制，见[瞄点规则](aim-point-offset.md)。1024试验的完整链路实测50.02～50.03FPS，CPU约0.90逻辑核、GPU56%～70%、内存约3.5GB；试验对比见[识别范围报告](recognition-1024.md)。以下引擎吞吐和早期负载表为640输入时记录，不能当作1024引擎的吞吐。

2026-11-04 实机测量，Delta v4、本机 TensorRT FP16 引擎、640×640 中心裁剪，实时服务保持运行。

| 口径 | 实测 |
|---|---|
| 1080p MJPG 实际采集/检测链 | 约 50 FPS；3500 帧记录为 50.033 FPS |
| TensorRT 引擎吞吐，不含输入输出搬运，启用基准 CUDA Graph | 268.592 次/秒，平均 GPU 3.720 ms，P95 7.108 ms |
| TensorRT 基准，包含输入输出搬运，不启用 CUDA Graph | 225.695 次/秒，平均 latency 4.747 ms，GPU 4.403 ms，latency P95 8.028 ms |
| 实时服务期间 GPU 占用 | 初次约 48%～63%；二次约 47%～63% |
| 系统内存 | 初次 2675/7620 MB，基准后 2770/7620 MB |
| CPU 进程占用 | 约 99.4%，即接近一个逻辑核的用量；机器有六核 |
| 温度 | 初次约50℃，基准后约52℃ |
| 板级输入功率 VDD_IN | 初次约6.6～6.7 W，基准后约6.5～7.0 W |

两个 TensorRT 基准均为 batch=1、5 秒短测，与实时服务共享 GPU。它们不是隔离测试，不包含相机等待、JPEG 解码、CUDA 预处理、CPU NMS 或游戏端延迟；不能把 226/269 次每秒当作实时游戏画面的帧率。GPU 计算时间的变异系数约32%～34%，动态调频和共享负载下存在波动。

## 加速与限制

模型已使用 TensorRT 本机 FP16 优化引擎，BGR→RGB/CHW/归一化使用 CUDA kernel。输入输出使用异步 CUDA 复制和 stream，输出缓冲为 pinned host memory。当前应用没有启用基准测试的 CUDA Graph。

现已部署异步libjpeg-turbo局部解码：从1080p压缩帧按原像素取640×640中心ROI，与GPU推理并行。完整程序ABAB比较保持50.01FPS，CPU用量从0.94～0.96逻辑核降至约0.755核；独立后端测试PTS帧龄P50从31.3降至28.6ms。取帧后推理及后处理仍约11.5ms；新旧路径本来都只上传ROI，不能将收益归因于减少1080p GPU搬运。预览/采集整图保留 `jpegdec` 路径，后处理NMS仍在CPU。

已实测安装的 `nvjpegdec` / `nvvidconv` 组合，多种JPEG模式都在有时限的测试内严重掉帧，未部署。详细计时、同图识别差异、线程背压验证与回退见[采集链路优化记录](pipeline-latency.md)。上表负载为优化前记录，并非当前版本的全面复测。

`nvpmodel -q` 显示 MAXN_SUPER；CPU/GPU 为动态调频，未锁最高频。`jetson_clocks --show` 观察到 GPU 当前306 MHz，允许上限1020 MHz，CPU上限1728 MHz。没有为制造高占用而强制锁频。

采集设备在 USB2 480 Mbit/s 链路上，V4L2 列出的1080p MJPG最高为50 FPS；720p MJPG最高60 FPS，没有1440p模式。当前不主动降到720p，保留用户要求的识别细节和采集源像素。若同时需要1080p及更高真实输入帧率，采集设备和整条连接链路须支持该模式。Nano有算力余量不代表输入帧率能越过采集设备上限。

## 复现与证据

```bash
v4l2-ctl -d /dev/video0 --get-fmt-video --get-parm --list-formats-ext
tegrastats --interval 1000
sudo jetson_clocks --show
/usr/src/tensorrt/bin/trtexec --loadEngine=engine/delta-force-c3baf0626e2160d3.engine \
  --duration=5 --warmUp=500 --iterations=100 --noDataTransfers --useCudaGraph
/usr/src/tensorrt/bin/trtexec --loadEngine=engine/delta-force-c3baf0626e2160d3.engine \
  --duration=5 --warmUp=500 --iterations=100
```

设备日志：`build/v4-runtime-benchmark.log`、`build/v4-transfer-benchmark.log`、`build/live-load.log`、`build/capture-modes.txt`。
