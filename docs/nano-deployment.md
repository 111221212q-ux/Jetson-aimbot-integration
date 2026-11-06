# Nano 模型与设备配置

项目使用 `profiles/*.json` 管理模型。`cs2` 与 `delta-force` 互相独立；替换三角洲模型不会修改 CS/CS2 配置。引擎、ONNX 和数据目录相对项目根目录解析。旧项目不参与运行，保留用于回退与样本验证。

## 较柔和的响应与目标锁定

JSON 的 `control.response_scale` 取值为 `(0,1]`，`control.integral_cap_scale` 和 `control.feedforward_scale` 为 `[0,1]`，省略均为1。三角洲开镜计算配置采用0.70/0.10/0.25：带宽乘0.70，P增益为同一延迟下默认值的70%、I增益为49%，保持名义阻尼比；积分输出上限为既有上限的10%，速度前馈为25%。CLI为 `--response 0.7 --i-cap 0.1 --ff-scale 0.25`；回环UDP热参为 `response=0.7;i_cap=0.1;ff_scale=0.25`。I上限减小时先裁掉存量再输出，`i_cap=0` 可关闭积分贡献。CS配置省略这些字段，保留默认响应。依据、比较与限制见 `docs/control-tuning.md`。

按住任一启用的触发键后，初次按类别优先级与准星距离选目标；随后以经过自身运动补偿的预测框关联同类目标，不因旁边目标更靠近准星而重新择优。锁定期间保持同一检测部位类别。失配时保留身份最多200ms，期间不发送预测辅助位移；超过窗口重新选择。松开触发键超过既有200ms保持窗后清除锁定，允许手动重新选人。更换目标、丢失后重获、或灵敏度切换导致重建时，重置速度/加速度估计并发布新epoch，控制拍清空积分、量化余量和前馈信任状态。

关联只依据几何重叠与运动预测，不能保证两个人完全重叠或交叉遮挡时身份不混淆；短暂漏检可能表现为辅助暂停。实机双人抖动与单人过冲仍需现场复测。

## 启动与切换

在项目根目录执行：

```bash
python3 scripts/models.py list
python3 scripts/models.py check delta-force
python3 scripts/models.py check cs2

# 使用采集卡，只记录检测和模拟控制，不发送 USB 报告
python3 scripts/models.py run delta-force --max-frames 300
python3 scripts/models.py run cs2 --max-frames 300

# 离线验证：替换为已有的 1920×1080 视频路径
python3 scripts/models.py run cs2 --video /path/to/sample.mp4 --max-frames 150
```

省略 `--max-frames` 持续运行；`Ctrl+C` 停止。默认模式是 `sim`，不打开鼠标输入或任何 USB 输出节点。`DET` 给出帧号、检测数、选中类别、置信度与源画面中的位移；`SIM` 是模拟控制命令；退出时 `DETECT_SUMMARY` 汇总帧数、检测帧数、目标帧数和处理吞吐。离线吞吐不等于采集卡帧率，也不等于端到端延迟。

当前机器另有一个运行中的临时服务，自动接入鼠标，辅助瞄准按用户要求开启。它不随开机启动。使用采集卡启动其他实例前，先停止它；停止后，接在 Nano 上的鼠标会暂时失去到电脑的透传：

```bash
systemctl status jetson-aimbot-passthrough
sudo systemctl stop jetson-aimbot-passthrough
```

CS/CS2 默认 T 阵营：`t_head` 优先，视野范围内没有头部时回退 `t_body`。切到 CT 阵营时，将 `profiles/cs2.json` 的两个 `targets` 标签改为 `ct_head`、`ct_body`。三角洲使用 `head`、`body`。头框瞄准其中心，身体框瞄准 65% 高度；这些是可编辑配置，不是模型精度结论。

## 替换模型接口

```bash
# 在 Nano 上使用新 TensorRT 引擎替换三角洲模型
python3 scripts/models.py replace delta-force \
  --engine /path/to/new.engine --labels body,head

python3 scripts/models.py check delta-force
python3 scripts/models.py run delta-force --video /path/to/sample.mp4 --max-frames 150

# 回退到上一次 replace 前的配置
python3 scripts/models.py rollback delta-force
```

标签必须按训练模型的真实顺序提供。如果新模型是 `head,body`，就写 `--labels head,body`；启动器按标签名称重新生成类别 ID。目标标签不存在、类别数不符、引擎无法反序列化时，命令失败，当前配置保持不变。若语义标签改名，先在配置中明确设置所需的 `targets`，避免猜测标签含义。

`replace` 先验证，再将模型复制为带 SHA256 前缀的独立文件，最后原子替换配置。上一份配置保存在同目录的 `.json.bak`，原模型文件保留。更改从下一次启动生效，正在运行的进程不会热切换模型。建议先停止旧进程，再替换、离线复测、重启。

模型契约：

- TensorRT 10，当前设备为 10.3；输入和输出数据类型为 FP32 或 FP16。
- 单输入、单输出；固定 batch=1，输入为 `[1,3,H,W]`，RGB CHW、除以 255。
- 原始 YOLOv8/11 检测输出 `[1,4+C,N]` 或 `[1,N,4+C]`，类别数与 `labels` 一致。
- 不接受已经内置 NMS 的端到端输出、分割、多输出或动态形状导出；这些格式需要对应解析器。
- `preprocess=letterbox` 使用整张 1920×1080 画面、等比缩放、114 灰色居中留边，并将输出框还原到源画面坐标。`crop` 使用上游的中心裁剪口径。

如果只有 ONNX，在这台 Nano 上构建引擎，再调用 `replace`：

```bash
/usr/src/tensorrt/bin/trtexec --onnx=/path/to/model.onnx \
  --saveEngine=/path/to/model.engine --fp16 --memPoolSize=workspace:1024
```

ONNX 导出需使用固定输入、batch=1、原始检测输出、不内置 NMS。更换 TensorRT、硬件或输入尺寸后重新构建引擎。`check` 可以验证接口兼容性，不能证明识别准确率、漏检率或跟踪稳定性；这些需要同一批已标注的三角洲样本比较。

## 采集与 USB 输出

三角洲配置使用 `MJPG`、1920×1080、50 FPS；3500 帧靶场记录测得 50.033 FPS。桌面为 2560×1440，采集卡交付 1080p；中心 640×640 裁剪保留采集源像素，不缩小或拉伸。配置支持 `NV12`、`MJPG`、`YUY2`，不把模型推理吞吐当成采集卡能力。详见 `docs/aim-evaluation.md`。

当前Delta按用户要求使用640输入引擎、原像素中心640×640和辅助圈半径300像素（直径600）。`delta-force-640`、`delta-force-1024` 两个具名配置可选；默认 `delta-force` 当前为640，1024试验曾实测完整链50.02～50.03FPS。头部 `y_pixels=5` 为最大额外下移量，`y_pixels_min_height=12` 在头框高≤12时取消额外下移、12～24线性过渡、≥24恢复5像素；身体0，原 `y_percent` 定位仍生效。说明见 `docs/aim-point-offset.md`，识别范围试验见 `docs/recognition-1024.md`。

三角洲的 `capture.mjpeg_roi=true` 启用异步libjpeg-turbo局部解码，降低采集后软件延迟和CPU用量。只保留最新完成帧，故障回退整帧MJPG；预览、整图采集、letterbox和离线输入使用原后端。默认false，可通过 `--mjpeg-roi` 显式启用。帧率仍受1080p50输入模式限制，实测与回退见 `docs/pipeline-latency.md`。本轮未重新进行实体延迟标定，保守保留75ms估计值。

`hidg` 使用复合 USB `/dev/hidg0`。识别进程启动时只打开端点，USB 网络接口继续存在。四字节报告包括按键位图和有符号 8 位的 X、Y、滚轮；16 位内部位移拆为 `[-127,127]` 的报告。只有端点成功接收的报告进入自身运动账本。设备的五键描述符将两个侧键分别透传为标准鼠标键 4 和 5，双侧键标定读取同一物理输入。三键描述符也可用于兼容部署。设备描述符由 `jetson-usb-hid-gadget.service` 装载；应用描述符变更时，USB 网络和鼠标会短暂重连。

真实鼠标需要接在 Nano 的 USB 主机口。不指定 `--mouse` 或指定 `--mouse auto` 时，自动接入所有提供相对 X/Y 位移和左键能力的鼠标；支持多只鼠标合并、拔插重连，以及启动时没有鼠标的等待状态。设备扫描约每半秒进行一次，和各鼠标的逐事件读取线程分开。键盘专用节点不会被接管，拔出鼠标会清除该鼠标持有的按键。先完成模拟验证，再显式运行：

```bash
sudo python3 scripts/models.py run delta-force --mode hidg

# 纯鼠标透传，辅助位移关闭
sudo python3 scripts/models.py run delta-force --mode hidg --passthrough
```

需要固定设备时，`--mouse` 使用真实路径或其 `/dev/input/by-id` 名称中的唯一子串。程序独占读取接入的鼠标。JSON 的 `aim_key` 支持 `fire`（左键）、`ads`（右键）、`both`（左右任一）、`any`（左右中任一）；两个配置使用 `any`。松键后仍有上游 200 ms 保持窗口；中键点击继续透传。离线视频拒绝真实输出。未进行游戏内闭环验证时，不把辅助效果标为已验证。

当前接入的鼠标是Razer Basilisk V3；自动模式不绑定型号。evdev节点属于 `root:input`，真实输出命令使用 `sudo python3 ...` 运行。复合HID描述符限制为前三键和垂直滚轮；控制算法仍可在本地读取鼠标侧键。

三角洲通道标定测得64.3ms；加上约10.5ms的正常帧处理，将运行态 `delay_ms` 推导为75ms。两组软件灵敏度槽均使用开镜场景估计 `[194,191]`，适配切换式开镜；不开镜灵敏度尚未标定。依据见 `docs/control-tuning.md`，原始通道日志见 `docs/aim-evaluation.md`。CS配置的60ms/100仍为占位输入。自动标定结果在当前进程内生效且跳过推理；重新标定后需重新核对处理延迟、更新JSON并重启。此启动器不向shell脚本回写。

上游 `hid/pad/p5g` 仍是独占 raw-gadget 的路径，需要相应内核支持，并可能影响 USB 网络。迁移配置默认不走这些模式。上游 WebUI 管理其 shell profile；这里的 JSON 模型入口通过 `scripts/models.py` 使用，尚未接入 WebUI。

## 构建与验证

```bash
bash scripts/compile.sh
python3 -m unittest discover -s scripts/test -p 'test_model_profiles.py' -v
```

构建使用 `pkg-config opencv4` 发现头文件和库路径，并在设备上执行控制、手柄和标定测试。具体部署结果记录在 `docs/nano-verification.md`。
局部JPEG解码还需要libjpeg-turbo开发头文件与库（Ubuntu包 `libjpeg-turbo8-dev`，本机版本2.1.2），编译链接 `-ljpeg`。

可用 `AIMBOT_BIN_DIR="$PWD/build/stage" bash scripts/compile.sh` 构建到独立目录，验证通过后再替换运行二进制。
