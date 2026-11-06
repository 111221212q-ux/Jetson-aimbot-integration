# Nano 验证记录

日期：2026-11-03～04。项目目录：`/home/nvidia/projects/Jetson-aimbot`，工作分支：`codex/nano-integration`，上游基点：`54485bd593b5e7ec5a31baad51a67654ee885f33`。

## 已验证

| 项目 | 结果 | 设备上的证据 |
|---|---|---|
| 设备编译 | 成功，使用本机 OpenCV 4.10、CUDA 12.6、TRT 10.3 | `build/final-build.log`、`build/hidg-build.log` |
| 控制、手柄、标定测试 | 三组全部通过；新增未发送位移不入账、成功位移只入账一次的测试通过 | `build/final-build.log` |
| 模型配置测试 | 6 项通过，含标签顺序、非法参数、离线输出限制、纯透传开关 | `python3 -m unittest discover -s scripts/test -p test_model_profiles.py -v` |
| CS/CS2 本机引擎 | ONNX 在本机生成 FP16 引擎成功；加载无跨设备警告 | `build/cs2-engine-build.log` |
| 三角洲 v6 本机引擎 | ONNX 在本机生成 FP16 引擎成功；加载无跨设备警告 | `build/delta-engine-build.log` |
| CS/CS2 离线推理 | 148 帧完成，32 帧含目标类别检测框，吞吐 41.03 FPS | `build/cs2-native-offline.log` |
| 三角洲离线推理 | 同一视频 148 帧完成，12 帧含目标类别检测框，吞吐 42.69 FPS | `build/delta-native-offline.log` |
| 采集卡模拟 | MJPEG、1080p30，60 帧完成，测得 30.18 FPS | `build/capture-native-sim.log` |
| 选目标与控制链 | 诊断 FOV=1000 的 CS 样本中，60 帧有 29 帧选中目标；记录 `SIM dx=2 dy=-2 output=disabled` | `build/control-chain-native-sim.log` |
| 拒绝错误模型 | 5 类 CS 引擎替换 2 类三角洲配置被拒绝，当前配置 SHA256 不变 | `build/rejected-replacement.log` |
| 真实鼠标透传 | 用户确认电脑光标能正常移动；45 秒窗口接收 44,436 份报告，累计 X=6806、Y=-5683，待发送位移为 0 | `build/mouse-passthrough.log` |
| USB 网络 | UDC 仍绑定 `3550000.usb`，`l4tbr0` 保留 `192.168.55.1/24`，SSH 可用 | SSH 与 sysfs 实测 |

上述离线视频是旧项目的 `input_5s.mp4`，并不是已标注的三角洲准确率测试集。默认 FOV=150 时该视频中没有框被选为控制目标；扩大 FOV 仅用来检查坐标与控制链，不修改默认配置。检测帧数是运行记录，不能当作召回率、准确率或两个模型的优劣比较。

## 控制算法回归

设备上执行 `arena.selftest`、`arena.eval ff_pi_acc`、`arena.integrate ff_pi_acc`、`arena.fps_eval ff_pi_acc` 均退出 0。使用隔离 venv 并继承设备现有 NumPy 1.23.5 / SciPy 1.8.0；这些不是仓库 requirements.txt 的推荐版本，因此这里记录实际环境，不宣称已验证推荐依赖版本。

默认律基线得到OVERALL=123.62，matched=114.66，worst mismatch=125.12，relock=386ms，fps delta=1.9%。FPS clean RMSE mean=22.18px，flaky为23.60px。共享arena评测与默认律保持不变；可选响应、前馈和目标生命周期处理的验证见下节。原始基线指标日志在 `build/arena-*.log`。

## 目标关联与计算配置

控制、手柄、标定三组设备测试通过，日志为 `build/calculated-{control,pad,calib}_test.log`。覆盖相邻目标距离排序交替、锁定目标漏检、恢复时重置速度/加速度与epoch、积分清空、相机位移补偿、FOV/类别边界、响应缩放、I热限幅归零与独立前馈缩放。Python配置测试11项通过，包含非法响应/前馈数值拒绝。录制靶场100帧回放：80帧有检测、67帧选中，正常退出；检测频率不作为准确率指标。

计算配置与仿真比较见 `docs/control-tuning.md`。四组arena命令均执行完成；更小过冲与更快稳定不代表所有默认120FPS指标优于基线，报告保留退化项。用户尚未实测该组参数的单人/双人手感，因此不宣称已修复实际游戏过冲和目标混淆。

## 鼠标自动接入验证

默认输入模式已支持所有相对位移鼠标的自动发现、多个输入合并和拔插重连。设备扫描在独立管理线程中运行，每只鼠标使用独立的逐事件读取线程。用户完成了两只鼠标的接入测试，并确认最终版本移动顺滑、拔插后正常恢复。

设备上重新编译鼠标模块并链接成功，日志为 `build/mouse-dedicated-build.log`；模型/启动配置测试现为7项全部通过，包含自动鼠标模式不传固定 `-D` 过滤器。可选的内核 uinput 自动测试已提供，但本机内核没有 uinput 模块，未运行该测试；这里的拔插结论来自实体鼠标日志及用户实测。

## 当前状态与限制

当前Delta1024原像素配置及头部下移3像素已部署。640/1024/640/1024正式隔离对比各300帧，1024两轮50.034/50.018FPS、预热后完成帧覆盖0；同100张靶场JPEG两边80帧检出，1024在原640外圈有143个框中心，计数不作为准确率。头部固定单帧重复回放100次均下移3像素，极小框边界、身体不变、标签顺序和非法参数通过；原生三组及13项配置测试通过。ONNX重新固定尺寸时139份非网格/形状常量哈希不变，640等尺寸输出逐位相同，1024独立DFL解码最大误差0.000183；坏网格/尺寸拒绝。详情 `docs/recognition-1024.md`，备份 `build/pre-1024/`，用户尚未试该1024及头部偏移组合。

最新局部JPEG解码构建见 `build/latency-async-build.log`，控制/手柄/标定三组测试及12项配置测试通过。损坏JPEG、尺寸不符、越界、非MCU对齐和错误后恢复均已覆盖；慢消费者背压和无效输入格式探针通过，整图采集仍保存1080p。完整程序ABAB四轮各250帧，均约50.01FPS，新后端预热后没有完成帧覆盖；100张相同JPEG检测回归有细微框变化，240个强框均保留同类别IoU≥0.8匹配。实测与限制见 `docs/pipeline-latency.md`，该轮不包含新的实体辅助效果或物理端到端延迟验证。

最终完整重编译及三组设备测试见 `build/final-roi-build.log`，12项配置测试见 `build/final-roi-profile-tests.log`，从 `/tmp` 的100帧SIM回放见 `build/final-roi-portable.log`。最终二进制已部署。此前同源码异步解码构建连续运行约4小时38分钟、835582帧、50.01FPS，278条分钟日志中277条50FPS、首条49FPS，没有服务自动重启或后端回退；夜间多为静止输入，不代表实战闭环效果。

靶场评估记录在 `docs/aim-evaluation.md`：3500 帧实测 50.033 FPS，部署本机重建 v4 引擎、中心原像素裁剪和三键任一触发。部署配置重放同一 100 帧有 80 帧检出、75 帧选中。中键编译日志 `build/middle-trigger-build.log`；控制、手柄、标定测试日志 `build/middle-{control,pad,calib}-test.log` 均通过，Python 配置测试 10 项通过。原有表格和鼠标章节记录的是各自验证场景，不代表当前模型的标注准确率。

- `jetson-aimbot-passthrough.service` 是运行中的临时服务，使用三角洲配置、自动鼠标输入；辅助瞄准已按用户要求开启，没有设置开机自启。
- 已验证鼠标透传、模型接口和检测链。三角洲通道延迟测得64.3ms，正常观测延迟估计75ms；开镜灵敏度槽194/191，响应/I上限/前馈为0.70/0.10/0.25。CS参数仍待标定；实际游戏稳定性与辅助效果尚待复测。
- 三角洲模型的准确率与稳定性尚未通过标注数据评估；本次交付提供可替换模型和可复现测试入口，没有宣称修复训练模型本身。
- 新增 JSON 模型入口尚未接入上游 WebUI；现阶段通过 `scripts/models.py` 使用。
- Nano 系统时间已校准到当前时间；直接访问 GitHub 仍被 TLS 证书校验拒绝，curl 报 `EE certificate key too weak`。未放宽证书校验。已部署项目和本地模型运行不依赖 GitHub 连通性。
- 旧项目 `/home/nvidia/projects/cs-aim-assist` 的源码、模型及已有未提交修改保留。
