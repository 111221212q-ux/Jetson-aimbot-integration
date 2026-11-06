# 原像素1024×1024识别范围

当前运行配置已按用户要求切回 **640×640原像素识别、辅助圈半径300像素**（直径600）。之后增加了头部尺寸限制，并将最大偏移改为5像素：头框高≤12不额外下移、12～24平滑过渡，见[当前瞄点规则](aim-point-offset.md)。身体与控制参数保留。以下为1024试验时的构建和验证记录，试验中的固定3像素描述为历史场景。

用户确认640配置的辅助表现可用，要求扩大识别范围，并检查整条流程能否维持50FPS。采集源仍为1920×1080 MJPG50；1024中心区域是 `(448,28)` 至 `(1472,1052)`，输入像素不缩小、不拉伸。相比640×640，边长增加60%，画面面积为2.56倍。

控制响应0.70、积分限幅0.10、前馈0.25、灵敏度194/191及辅助圈半径150像素保留。识别画面范围与辅助目标选择圈是两个设置：本次扩大检测画面，选目标仍在原来的150像素半径内。鼠标独立读取、热插拔、HIDg复合USB网络路径不变。

头部目标的 `y_pixels=3`：在百分比瞄点基础上向下3个采集源像素，限制在头部检测框上下边界内；身体保持原80%参数、固定偏移0。该偏移在坐标回映后应用，因此不随输入尺寸或等比缩放倍数放大。CLI为与 `-c` 同序的 `--target-y-pixels 3,0`，省略为全0；通过JSON的 `targets` 按标签绑定。预览标记和实际控制共用同一计算。固定真实单头画面回放100帧，100次瞄点均下移3像素，另有极小头框、负偏移限幅、身体不变、标签重排和非法CLI测试；该固定画面验证不是100个独立人物样本。

## 实机性能与识别范围

独占相机、无其他推理任务，按640/1024/640/1024交替各300帧，预热30帧后统计。均为1080p50源、异步局部JPEG解码、原像素输入、SIM输出；不发送USB位移。最初一轮因同时运行离线回放而被排除，正式数据为下表。

| 指标 | 640，两轮 | 1024，两轮 |
|---|---:|---:|
| 完整采集/检测链FPS | 50.011 / 50.012 | 50.034 / 50.018 |
| 取帧后处理P50 | 11.519 / 11.549ms | 13.462 / 13.446ms |
| 取帧后处理P95 | 11.599 / 11.638ms | 15.265 / 15.293ms |
| 独立线程解码P50 | 9.970 / 9.966ms | 12.336 / 12.355ms |
| 完成帧排队P50 | 0.028 / 0.030ms | 0.025 / 0.025ms |
| 预热后完成帧覆盖 | 0 / 0 | 0 / 0 |
| CPU等效逻辑核 | 0.771 / 0.781 | 0.892 / 0.905 |

1024维持输入模式的50FPS上限。解码和取帧后处理并行，不能简单把两者之和当作每帧周期；单帧观测延迟可能增加，不能由帧率不变推断延迟不变。本次没有重新物理标定，保留原75ms运行估计及控制参数，实际游戏闭环体验待试用。

同100张原始靶场JPEG生成一份全分辨率无损视频，用同一新版二进制分别执行两个原像素模型：640和1024均80帧有框，总框数252/325；1024有143个框中心位于原640范围之外，证明外圈画面进入识别。遥测框坐标为全源1920×1080坐标，外圈判断以源中心(960,540)为准。画面更宽会改变上下文、边界和检测结果，这些未标注计数不能作为准确率或召回率。

部署后负载短采样：进程CPU约90%（100%=一逻辑核，设备六核）、GPU56%～70%、内存约3545/7620MB、温度约52℃、VDD_IN约8.7～8.9W。CPU和内存仍有余量，GPU为动态调频；未锁频、未更改电源模式。更高同分辨率真实输入帧率仍受采集卡1080p50限制。

正式数据 `build/native-1024/live-summary.json`；同图计数 `build/native-1024/recorded/summary.json`；头部偏移 `build/native-1024/head-shift/summary.json`；负载 `build/native-1024/live-load.log`。原生控制/手柄/标定三组和13项配置测试通过，日志 `build/head-offset-build.log`；包含预览标记共用瞄点函数的最终链接为 `build/head-offset-relink.log`。

## 部署与切换

当前默认 `profiles/delta-force.json` 使用1024引擎：`engine/delta-force-1024-a5a12269aa414ca9.engine`，引擎SHA256 `a5a12269aa414ca97fc29276854edea324e8c7f760fade7608727b7e1dac28f3`。部署二进制与 `build/head-offset-stage/aimbot` SHA256均为 `c9b18a4c7e5e578c40b96c283392d6172b803010da8ca94a623c1928f1b3a6b2`。

实时服务已记录启动首分钟49FPS、下一分钟50FPS，模型日志明确1024×1024；服务active、自动重启计数0。Razer鼠标已接入，UDC保持3550000.usb、USB网络192.168.55.1可用。13项配置测试与激活引擎契约验证通过。实际游戏手感尚待用户试用。

独立配置 `delta-force-640` 和 `delta-force-1024` 都保留头部3像素偏移；CS/CS2配置保留。启动器默认仍为SIM，真实输出需明确 `--mode hidg`；与当前服务争用相机前先停止服务。当前临时服务运行默认 `delta-force`，未设置开机自启。只调整头部偏移可改当前JSON目标的 `y_pixels` 后重启服务；0恢复原头部中心。

改动前完整二进制及默认配置成对保存于 `build/pre-1024/{aimbot,delta-force.json}`。`python3 scripts/models.py rollback delta-force` 可恢复改动前640配置（包括原0像素固定偏移），再重启服务。需要仅切识别尺寸而保留3像素偏移时，使用对应 `delta-force-640` 配置。所有替换引擎仍经接口契约、类别和哈希验证。

性能/回放复现源码：`scripts/benchmark_recognition_sizes.py`、`scripts/test/compare_recognition_sizes.py`、`scripts/test/verify_head_pixel_shift.py`。实时性能测试必须独占相机并停止其他推理；设备 `build/benchmark-native-1024.sh` 使用有时限临时单元与EXIT/TERM恢复处理。离线回放只用SIM，单独执行，不能与实时性能基准同时运行。

## 模型构建与数值验证

现有Delta v4只有固定640 ONNX，没有原始PT；权重不变，通过 `scripts/specialize_yolov8_onnx.py` 对已验证的Ultralytics8.3.235 YOLOv8 Detect图重新固定输入尺寸。修改两份8/16/32步长半网格坐标、一份步长表、两份DFL reshape形状及图输入/输出尺寸。其余139份初始化张量序列化哈希逐项保持一致；节点拓扑和卷积权重保留。对未知网格/拓扑和不合适尺寸拒绝输出，原640 ONNX及引擎保留。

1024模型输入 `[1,3,1024,1024]`，输出 `[1,6,21504]`。1024/8、/16、/32三层网格分别为128²、64²、32²，合计21504；原640为8400。中心参考点由320变为512，现有采集线程按模型尺寸自动处理，不需修改控制或采集源码。

`scripts/test/validate_onnx_specialization.py` 验证：原640模型与同尺寸重新固定的模型，在同一靶场图片上输出逐位相等；1024网格与已安装Ultralytics8.3.235的 `make_anchors` 逐项相等；暴露原始DFL输出，以NumPy独立进行softmax、积分投影和框坐标解码，与ONNX结果最大绝对误差0.000183像素。错误网格、1000尺寸、0尺寸均被拒绝。ONNX checker与严格形状推导通过。该验证检查模型结构与数值，不是标注准确率测试。

源ONNX SHA256：`771ad33bce752b7f94c566f25c8a78cbcc898cd38f9863d4d27dd997f403e024`。

1024 ONNX SHA256：`20616d65686347d49a860077f408f3de4e7c575c06702b0a81c0258602437004`。

```bash
python3 scripts/specialize_yolov8_onnx.py onnx/delta-force-v4.onnx onnx/delta-force-v4-1024.onnx --size 1024
python3 scripts/test/validate_onnx_specialization.py onnx/delta-force-v4.onnx \
  build/jpeg-regression/input/frame-011.jpg --output build/native-1024/onnx-validation.json
/usr/src/tensorrt/bin/trtexec --onnx=onnx/delta-force-v4-1024.onnx \
  --saveEngine=engine/delta-force-v4-1024-native.engine --fp16 --memPoolSize=workspace:1024 --skipInference
```

接口依据为与模型元数据版本一致的[Ultralytics8.3.235 Detect](https://github.com/ultralytics/ultralytics/blob/v8.3.235/ultralytics/nn/modules/head.py)及[make_anchors](https://github.com/ultralytics/ultralytics/blob/v8.3.235/ultralytics/utils/tal.py)。构建/验证工具使用设备上已有ONNX、NumPy、ONNX Runtime、PyTorch和Ultralytics；运行TensorRT模型不依赖这些开发工具。
