# 三角洲靶场评估

设备会话：`dataset/range-20261103151840`。数据保存在 Nano 本地，没有上传画面。

## 采集口径

记录 3500 帧，时间跨度 69.933 秒，按帧时间戳计算为 50.033 FPS；保存 120 张 1920×1080 JPEG。比较时跳过前 10 秒，均匀选择 100 张画面，使用同一个 MJPEG 视频输入各模型。样本包含近距离开镜和远距离假人。

桌面输出为 2560×1440，采集设备提供的是 1920×1080。采集卡没有列出原生 1440p 模式。两者均为 16:9，但采集链已经降低分辨率，软件无法恢复丢失的像素。

运行配置使用 1080p50 MJPG 和中心 640×640 裁剪，裁剪区域保持采集帧原像素，不进行缩小或拉伸。它只识别画面中心区域。`letterbox` 可保留整幅视野，采用等比缩放和留边。当前 MJPG 路径仍解码整幅图再裁剪，裁剪不减少 USB 传输量。

采集的 `processing_ms` 中位数为 11.697 ms，只统计取得帧后的处理时间，不含采集卡、游戏渲染和 USB 输出延迟，不能当作端到端延迟。

## 同样本模型比较

以下为置信度 0.25、FOV 半径 150、头部优先、身体后备时的结果。框坐标均还原到采集源坐标。

| 引擎 | 预处理 | 有检测框的帧 / 100 | 有头部框的帧 / 100 | 选中目标的帧 / 100 |
|---|---|---:|---:|---:|
| v6 | letterbox | 11 | 7 | 1 |
| v6 | crop | 51 | 7 | 49 |
| v4 | letterbox | 85 | 81 | 76 |
| v4 | crop | 80 | 75 | 76 |

这批数据未逐框标注，以上是检出频率和选择频率，不能解释为准确率、召回率，也不能证明实战闭环更稳定。v4 在这批靶场画面中更适用；近距离开镜仍出现部分身体框偏大和漏头部的问题。

原始结果：会话目录下 `evaluation/summary.json`、`evaluation/samples.json` 和各案例的 `events.detections.jsonl`。复现：

```bash
python3 scripts/evaluate_session.py dataset/range-20261103151840 \
  --engine v4=engine/delta-force-v4-imported.engine \
  --engine v6=engine/delta-force-v6-native.engine --max-samples 100
```

比较用的 v4 导入引擎有跨设备 TensorRT 警告。部署引擎从同一 v4 ONNX 在这台 Nano 上重建，构建日志为 `build/delta-v4-engine-build.log`。部署配置离线重放相同 100 帧，得到 80 帧有检测、75 帧选中目标，日志为 `build/v4-native-final.log`；该次使用下述置信度及身体偏移，与上表配置有差别。

## 部署配置与选择依据

- `delta-force` 使用本机 v4 FP16 引擎，SHA256 为 `c3baf0626e2160d3803e33226cd0f31afa010f521bb5409fe535e8d44f0545d5`。v6 文件和上一份 profile 保留，模型更换仍使用 `scripts/models.py replace/rollback`。
- `confidence=0.35`：在 v4 crop 同样本扫描中，0.25 与 0.35 都有 80 帧检出和 76 帧选中；提高阈值过滤低置信度候选，阈值没有人工标注精度保证。
- 头部偏移 50%；身体后备改为 `y_percent=80`，即从框顶部向下 20%。它遵循原模型作者的身体后备瞄准规则；远处样本中的身体后备点因此更接近可见头部。身体框高度本身仍可能有误差。
- 保持 FOV=150。开镜运行态的增益、像素/count换算、正常处理延迟估计和目标持续关联依据见 `docs/control-tuning.md`；它们是运行配置与生命周期处理，不替换默认arena律。
- 两个游戏 profile 均为 `aim_key=any`：左键、右键、中键任一个按住均可触发，保留原有 200 ms 松键保持窗口。中键点击本身继续透传，未修改其游戏绑定。
- 鼠标热插拔沿用已由用户确认顺滑的每设备独立读取线程。
- 当前临时服务设置 `Restart=always`、间隔 1 秒；进程退出可恢复，但这不修复 Windows USB 网卡的 DHCP 掉线，也不是开机自启。

## 模型来源与候选

现有 v4/v6 ONNX 的 Git blob 哈希与 [YOLO_DeltaForce 原仓库](https://github.com/advent259141/YOLO_DeltaForce)一致：v4 `36837de4db66c6829eb72bf9ffa5e372ccf6bca1`，v6 `5e0e3f2145fd45e5f8d407ed7b58071be991268a`。[作者说明](https://github.com/advent259141/YOLO_DeltaForce/blob/main/README.md)将 v4 列为可用于靶场的模型；[推理代码](https://github.com/advent259141/YOLO_DeltaForce/blob/main/main.py)使用中心 640 裁剪、body/head 类别和身体上部 20% 后备点。ONNX 元数据为 Ultralytics 8.3.235、固定 640 输入、原始 YOLO 输出，并标有 AGPL 许可信息；分发前需核对原仓库与权重的具体许可。

还检索了 [MossyModels Delta 列表](https://mossymodels.com/model/863)、[Roboflow Delta 数据集](https://universe.roboflow.com/zdspdk/delta-force-wtowy-uayhw)和[六类别 YOLOv11 付费发布](https://www.patreon.com/sugaraigogo/posts/delta-force-onnx-173374262)。这些来源尚未取得可核验且可本地比较的权重，广告训练集数量和发布者指标不足以证明优于本机 v4；没有购买模型或调用远程识别 API。

[Fragmentaim/Auto_aim](https://github.com/Fragmentaim/Auto_aim)提供 Windows DXGI、ONNX Runtime/TensorRT 和 DLL 输入路径，不是 Nano 部署替代品，也没有可直接验证的三角洲新权重。可参考其尽早裁剪和减少队列积压的思路；其循环时间不能直接当作整条链路延迟。当前 GStreamer appsink 已使用丢弃旧帧及单帧缓冲。

## 验证与待测

Nano 上控制、手柄、标定三组测试通过，模型启动配置 10 项通过。控制测试覆盖中键单独触发、左右键保持可用、点击位保留，以及 `both` 模式不被扩展为中键触发。配置测试覆盖非法置信度、标签缺失和离线视频禁止真实输出。

中键实体操作和实际辅助手感仍需用户实测。开镜倍率、游戏灵敏度或分辨率改变后，需要重新核对物理换算。

## 开镜场景延迟标定

2026-11-04 00:09:53 触发的标定有效，用户确认游戏画面处于开镜状态。不能根据未按住右键推断游戏一定没有开镜。有效激励段 8/8；采样间隔 19.91 ms；有效样本 248/249；静止噪声 X/Y 为 0.013/0.012 px/帧。尾迹延迟 64.3 ms（MAD 6.0 ms），停止沿 68.1 ms，起始沿 66.3 ms；逐轴尾迹中位 X=64.3、Y=65.2 ms。保存 `delay_ms=64.3`。配置只有一个环路延迟字段，没有分别存储开镜和普通视角延迟。

原始日志在 `build/range-calibration.log`。`build/hips-calibration.log` 和同名summary是这轮采样的工作文件，文件名不能证明实际视角状态。用户确认倍率、游戏灵敏度与DPI未变；屏速推导的X194/Y191作为开镜场景的灵敏度估计使用，推导和不确定性验证见 `docs/control-tuning.md`。正常推理并不包含在跳过推理的64.3ms通道标定中，运行态75ms是加上约10.5ms处理耗时后的估计。

实际闭环跟随、抖动和过冲尚需用户在靶场复测。性能测量见 `docs/nano-performance.md`。
