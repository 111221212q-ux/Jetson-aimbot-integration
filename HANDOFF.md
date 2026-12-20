# Jetson 项目交接

**核对日期 2026-11-26（北京时间）**。本文面向接手项目的 AI 和维护者，记录 Windows 工作树、Nano 部署、运行入口、历史验证证据以及恢复方法。设备状态会随控制台操作变化，开始工作时先重新读取状态。

## 1. 接手时先做什么

1. 阅读 [AGENTS.md](AGENTS.md) 的作者约束。控制链改动要先复现基线，再跑 `arena` 四组评测。涉及 `.cu` 的交付需要 Nano 本机构建和验证。
2. 在 Windows 工作树运行 `git status --short`，通过 SSH 在 Nano 部署目录运行同一命令。两边都是已修改的工作树。按任务范围逐文件对照，保存用户已经做的改动。
3. 读取 Nano `/api/state`，确认当前游戏、实际监听与推理状态、保存的模型和采集模式。网页选中的游戏卡片可能跟运行中的游戏不同。保存配置和重启应用也是两个动作。
4. 选择对应子系统的入口和验证命令。试新引擎、采集或控制改动时先跑固定输入和 `sim`，实机测试使用本地练习环境。切换游戏或重启识别服务会让接到 Nano 的鼠标短暂重新接入。
5. 发布前记录已验证的目标文件、模型哈希、部署前配置、验证口径和回退位置。性能指标注明输入源、几何尺寸、前台状态和采样窗口。

## 2. 主机、仓库与权限

| 对象 | 当前环境 |
|---|---|
| Windows 工作树 | `<repo-root>`，PowerShell，Python 3.10.11，Git LFS |
| Nano 部署根目录 | `/home/nvidia/projects/Jetson-aimbot`，SSH 账号 `nvidia` |
| Nano 系统 | Jetson Orin Nano 8GB，aarch64，Jetson Linux R36.4.3，Python 3.10.12，OpenCV 4.10.0，TensorRT 10.3.0，`nvcc` 12.6 |
| 项目分支 | 两端均名为 `codex/nano-integration` |
| 源码仓库 | Windows 的 `origin` 指向上游，`private` 指向 [GitHub 仓库](https://github.com/111221212q-ux/Jetson-aimbot-integration) |
| 设备入口 | 控制台 `http://192.168.55.1:8765/`，SSH `192.168.55.1:22`，PC 抓屏默认 `192.168.55.1:18804`，OBS 推流默认 `192.168.55.1:18805` |

**Windows Git 提交、Nano 源码、设备现场二进制和已保存参数是四份不同的证据。** Nano 的旧 HEAD 不能代表实际运行版本。两端关键源码文件的字节哈希有差异，比较源码时还需考虑换行符。Windows 的未提交改动分布在 `src/`、`scripts/`、`webui/`、`profiles/` 和 `docs/`，AY 1113 两个引擎也尚未跟踪。新机器检出后，需要另取这些未发布文件。Nano 上刚调的阈值、目标类别或武器设置以设备 JSON 为准，修代码以保留 Windows 工作树和 Nano 定向差异为前提。

SSH 使用已有专用密钥。以下命令只引用密钥路径。换电脑时使用已获授权的凭据和仓库账号。密码、私钥内容、访问令牌、CSRF 和主机配置备份不进入项目文档或 Git。

```powershell
Set-Location '<repo-root>'
git status --short
git branch -vv
git remote -v
git lfs status
$nanoKey = Join-Path $env:USERPROFILE '.ssh/<your-jetson-ssh-key>'
ssh -o BatchMode=yes -o ConnectTimeout=5 -i $nanoKey nvidia@192.168.55.1 'cd /home/nvidia/projects/Jetson-aimbot && git status --short'
```

> 2026-11-26 核对时，Nano 的 `date` 显示 2026-06-07，和 Windows 的日历日期不同。排查跨机器事件时并列记录两侧时间、boot ID 和进程 PID。不能直接把两侧日志的墙钟拼成一条时间线。PC 串流延迟由协议的单调时钟映射计算。

## 3. 目前运行的配置

以下是 `GET /api/state` 的现场快照。四个游戏都返回 `ready=true`。当时仅 APEX 在运行，串流已连接，辅助开关开启，进程启动后重启计数为 0。风扇处于 `cool`，抽样约 3,962 RPM、59.6 °C。

| 游戏 profile | 现场配置的 TensorRT 引擎（位于 `engine/`） | 2K 桌面中心裁剪 → 模型输入 | 保存的观测延迟 / 置信度 |
|---|---|---|---|
| `delta-force` | `delta-force-yolo26-416-ay1113-e1e6039ab89eabff.engine` | 932 → 416 | 39.6 ms / 0.50 |
| `cs2` | `cs2-yolo26s-640-402f839e29ce6d24.engine` | 1280 → 640 | 60 ms / 0.40 |
| `apex` | `apex-yolo26m-416-f67be83155e0a5e7.engine` | 932 → 416 | 31.7 ms / 0.50 |
| `valorant` | `valorant-yolo26s-640-bbf1d3f5ff94e9ef.engine` | 640 → 640 原像素 | 33.8 ms / 0.40 |

- 三角洲另有 AY 1113 的 `delta-force-yolo26-640` 变体，默认 640 → 640，也保留旧的非 AY `delta-force-640`、`delta-force-1024` 变体。切换前查看型号、输入尺寸和缩放方式。
- CS2 的模型区分 `ct_head`、`ct_body`、`t_head`、`t_body`。现有 CS2 profile 和运行时阵营开关一同决定可用类别。
- 现用 APEX 模型类别顺序为 `body,teammate,down,fake`。现用无畏契约模型包含 `body,orb,recon_device,negative,flash_1,flash_2,flash_3,flash_4`，没有头部类别。保存目标顺序允许用户另行选择，不能从引擎文件名推断。
- 采集 FPS 目标来自现有 Windows 注册任务参数 `--fps 155`。`scripts/pc_sender.ps1 -Action Install` 当前写入 `--fps 120`。重新注册前核对任务参数，避免无意改回 120。profile 中的 `nominal_fps` 同样需要单独查看。发送端命令行不含 `--game`：槽位由控制台 `service.pc_game_code` 下发，缺失时发送端保持空闲，不做猜测。
- APEX 此次现场抽样输入约 124.3 FPS，完成推理约 74.9 FPS，设备处理 P50/P95 约 11.05/11.17 ms，源帧到结果 P50/P95 约 20.30/25.21 ms。这一窗口只用于提供排障基线。三角洲 AY 1113 416 前一轮实际部署后的样本约 120–132 FPS，与本次 APEX 的 GPU 负载和输入不同。

```powershell
$base = 'http://192.168.55.1:8765'
$state = Invoke-RestMethod "$base/api/state" -TimeoutSec 5
$state.service | Format-List
$state.pipeline | Format-List
$state.games | ForEach-Object {
    [pscustomobject]@{
        Game = $_.id
        Ready = $_.ready
        Engine = $_.profile.engine
        Source = $_.profile.capture.source
        Crop = $_.profile.capture.pc.crop_size
        Input = $_.profile.capture.pc.input_size
    }
}
Get-ScheduledTask -TaskName 'DisplayStream','DisplayStatus' | Select-Object TaskName,State
(Get-ScheduledTask -TaskName 'DisplayStream').Actions | Select-Object Execute, Arguments, WorkingDirectory
```

## 4. 运行链和代码地图

Windows 抓屏模式用 DXGI 获取游戏所在前台显示面，裁剪中心区域，按 profile 决定是否缩放。BGR 帧通过无损编码和私有 USB 网口发送，Nano 校验、解码、预处理后进入 TensorRT。候选框在统一坐标系中交给关联、估计和控制，输出经 HIDG 与真实鼠标输入合并。另一输入模式通过 UVC 采集卡进入 Nano。两条采集路径最终使用同一个核心程序。

| 改动方向 | 先读的文件 | 观察点 |
|---|---|---|
| 启动参数、模型和 JSON | [scripts/models.py](scripts/models.py)、[profiles/](profiles/) | schema、输入契约、标签顺序、目标列表、`launch_command`、SIM/真实输出 |
| Nano 控制台 | [webui/nano_server.py](webui/nano_server.py)、[webui/nano_backend.py](webui/nano_backend.py)、[webui/nano_static/](webui/nano_static/) | `/api/state`、字段保存、变体切换、保存并应用、日志和风扇 |
| PC 抓屏与便携包 | [scripts/pc_client.ps1](scripts/pc_client.ps1)、[scripts/pc_doctor.py](scripts/pc_doctor.py)、[scripts/build_pc_portable.py](scripts/build_pc_portable.py)、[scripts/pc_sender.ps1](scripts/pc_sender.ps1)、[scripts/pc_capture.py](scripts/pc_capture.py)、[scripts/pc_dxgi.py](scripts/pc_dxgi.py)、[scripts/pc_geometry.py](scripts/pc_geometry.py)、[scripts/pc_resize.py](scripts/pc_resize.py) | 免安装便携包（`build/pc-portable/display-link.zip`，控制台 `/download/display-link.zip`）、多屏与分辨率自动跟随、前台匹配、DXGI 获取/回读、原生 BGRA→BGR、发送端与状态面板任务管理 |
| 编码与传输 | [scripts/pc_codec.py](scripts/pc_codec.py)、[scripts/pc_protocol.py](scripts/pc_protocol.py)、[src/io/pc_reader.h](src/io/pc_reader.h)、[src/io/pc_decode.h](src/io/pc_decode.h)、[src/io/pc_protocol.h](src/io/pc_protocol.h) | NPC1、协商、CRC、帧龄、连接 epoch、队列覆盖和回执 |
| 采集、推理、准星 | [src/main.cu](src/main.cu)、[src/io/capture.cu](src/io/capture.cu)、[src/core/trt.cu](src/core/trt.cu)、[src/io/trt_graph.h](src/io/trt_graph.h)、[src/io/reticle.h](src/io/reticle.h) | 入口、UVC/PC 分支、输出解码、CUDA Graph、红点 ROI |
| 追踪与控制 | [src/core/target_lock.h](src/core/target_lock.h)、[src/core/estimator.cu](src/core/estimator.cu)、[src/core/control.cu](src/core/control.cu)、[src/core/tracking_lead.h](src/core/tracking_lead.h)、[src/core/state.h](src/core/state.h)、[arena/](arena/) | 失配、目标 epoch、帧时间、自身位移补偿、前馈和模拟基线 |
| 标定 | [src/core/calib.cu](src/core/calib.cu)、[src/io/calib_run.cu](src/io/calib_run.cu)、[docs/pc-recalibration.md](docs/pc-recalibration.md) | 标定触发、测量样本、通道延迟与保存值 |
| 鼠标输入与 HID | [src/io/hid_mouse.cu](src/io/hid_mouse.cu)、[docs/usb-identity.md](docs/usb-identity.md) | evdev、热插拔、按键透传、`/dev/hidg0` |
| 武器与配置联动 | [scripts/recoil.py](scripts/recoil.py)、[scripts/recoil_library.py](scripts/recoil_library.py)、[data/recoil/](data/recoil/)、[webui/nano_static/recoil.js](webui/nano_static/recoil.js)、[src/core/recoil.h](src/core/recoil.h)、[src/core/ballistics.h](src/core/ballistics.h)、[src/core/auto_fire.h](src/core/auto_fire.h)、[src/io/weapon_slots.h](src/io/weapon_slots.h) | 默认曲线、当前游戏和武器槽、运行期状态、保存与校验 |
| 画面方向提示与风扇 | [scripts/pc_visual_radar.py](scripts/pc_visual_radar.py)、[webui/visual_radar.py](webui/visual_radar.py)、[webui/nano_fan.py](webui/nano_fan.py) | `/api/visual-radar`、Windows 状态面板（主屏右下角，前台全屏时自动隐藏）、`nvfancontrol` 回读 |

### 运行时配置的边界

- `profiles/<game>.json` 是 Nano JSON 控制台为该游戏保存的选择。`profiles/<variant>.json` 提供模型变体。变体的标签、输入形状、预处理和裁剪需要一起核对。切换变体应保留适用的用户设置，按标签语义迁移 `targets`。
- `labels` 的索引必须等于模型类别 ID。`targets` 是类别的选择、优先级和瞄点设置，属于另一层。保存编辑比较 `labels`、`targets` 和置信度三处。三角洲上轮部署时只移除了新版不存在的 `laotai`。之后设备保存的目标顺序已变化，接手时应重新读设备。当前现场读出 `head,body,tool,gouzi,yehuodun,fyb,ai`。
- `recoil`、自动开火、武器槽、跟踪和采集等字段由前端、后端白名单、`scripts/models.py` 和实际 CLI 共同约束。改一端时逐层检查数据类型、单位、默认值和旧配置兼容。提交前查看 `git diff`，避免用某个模板覆盖用户其他设置。
- 当前生效的是 `webui/nano_server.py` 加 `nano_static/` 的 JSON 控制台。仓库也保留 `webui/server.py`、`webui/static/` 和 `scripts/game/template.sh.example` 的另一套入口。这些上游说明对应 shell profile 和其他输出路径。维护现网前先核对 systemd 的实际 `ExecStart`。
- PC 新帧受前台、分辨率、游戏窗口和 USB 会话约束。输入停止时鼠标物理透传仍可工作。帧龄预算是丢弃上限。调小上限可能导致更多丢帧。

## 5. Nano 服务和 Windows 任务

| 入口 | 现场位置或作用 |
|---|---|
| `jetson-nano-console.service` | 开机服务，`/etc/systemd/system/jetson-nano-console.service`，启动 `/usr/bin/python3 /home/nvidia/projects/Jetson-aimbot/webui/nano_server.py` |
| `jetson-aimbot-passthrough.service` | 由控制台管理的 transient unit，启动 `scripts/models.py run <game> --mode hidg`。切换游戏后重新创建。服务名历史上叫 passthrough，实际也承载识别 |
| `jetson-usb-hid-gadget.service` | `/etc/systemd/system/jetson-usb-hid-gadget.service`，调用 `/usr/local/sbin/jetson-usb-hid-gadget`，在 L4T USB 复合设备上提供 `/dev/hidg0` |
| `nv-l4t-usb-device-mode.service`、`nv-l4t-usb-device-mode-runtime.service` | USB 网络配置。Nano 的 `l4tbr0` 当前为 `192.168.55.1/24` |
| `nvfancontrol.service` | 系统温控。控制台通过 `webui/nano_fan.py` 操作和回读；`jetson-fan-pwm.service` 当前 disabled |
| Windows `DisplayStream` | 登录后运行 `build/tools/pc-capture-venv/Scripts/pythonw.exe`，按控制台发布的槽位码与几何选择捕获。状态 `build/pc-input/sender-status.json` |
| Windows `DisplayStatus` | 独立的状态面板任务，在同一仓库为工作目录运行。它与抓屏发送任务独立 |

控制台 GET `/api/state` 用于诊断，GET `/api/visual-radar` 是叠层数据入口。配置、切换和关机走受限 POST `/api/action`。维护时保持 USB 专网绑定和已有请求校验。单纯查看状态使用 GET；要应用配置时使用控制台对应的按钮。Nano 正常关机可用控制台的「关闭 Nano」，有已获授权的 SSH 管理权限时也可用 `sudo systemctl poweroff`。

```bash
# Nano，先收集只读信息
cd /home/nvidia/projects/Jetson-aimbot
systemctl status jetson-nano-console jetson-aimbot-passthrough jetson-usb-hid-gadget --no-pager
systemctl show jetson-aimbot-passthrough -p MainPID -p NRestarts -p ActiveState
journalctl -u jetson-aimbot-passthrough -n 160 --no-pager
journalctl -u jetson-nano-console -n 80 --no-pager
ip -br -4 addr
ls -l /dev/hidg0
```

## 6. 模型、数据和最新 AY 发布

`engine/` 存 Nano 的 TensorRT 引擎，`onnx/` 存发布的源模型。两处大文件通过 GitHub Releases（标签 `models-v1`）分发，不再占用 Git LFS 流量；新检出后执行 `python3 scripts/download_models.py --pack recommended`（或 `onnx` / `all`）自动下载并校验 SHA256，再确认 `contract.sha256` 并在目标设备反序列化。引擎绑定 TensorRT 和设备环境。不同 GPU、TensorRT 或插件版本需要取 ONNX 在目标设备重建。

### 选择和替换

1. 优先 `python3 scripts/models.py list` 查看实际 profiles，再 `check <profile>` 核对引擎路径、SHA256、形状、数据类型和输出格式。现有格式包括原始检测 `raw` 及端到端 `end2end`。AY 1113 使用固定 `1×3×H×W` RGB 输入和 `1×300×6` 输出。
2. 替换前记录 ONNX 和引擎 SHA256、准确类别顺序、解码格式、配置的模型输入/裁剪、旧引擎路径和真实目标类。来自第三方的未知模型先读元数据并隔离验证，保留来源和许可记录。
3. 在 Nano 运行 `/usr/src/tensorrt/bin/trtexec` 构建 FP16 引擎。先写 staging 文件。可参考下文 AY 的构建日志选择一致的 build 参数。不同 builder 优化级别和计时缓存可能产生不同文件哈希。
4. 用 `scripts/models.py replace <profile> --engine <file> --labels <exact-order> --output-format <raw|end2end>` 更新候选。该命令会校验契约、保存 `.json.bak` 并原子写入。模型类别改名或删除时先准备兼容的候选 profile，通过验证后再改现用配置。模型切换从下一次启动开始生效。
5. 候选用相同回放确认非空输出和合法类别，使用同一套标注测头、身体、远处小框及负样本误检。实机环境至少复核一次原本的输入几何和显示状态。控制台 `ready` 只说明配置和文件可用。

### 三角洲 AY 1113

用户确认两版在验证集表现相同时优先用 1113。416 和 640 分别对比了 AY 1020 的同尺寸模型。2,358 张有标注的图片中，头部和身体的 AP、评测阈值上的 precision/recall 与同尺寸旧版一致。评测不含空标注负样本和新增类的专项准确率。416 走原 932→416；640 走原像素 640。类别顺序为 `body,head,teammate,ai,tool,down,fyb,gouzi,yehuodun`。旧 `laotai` 在新版类别中被移除。

| 尺寸 | 源模型 SHA256 | 部署引擎与实测 GPU 计算中位数 |
|---|---|---|
| 416 | `400dc8a428074b7cfa8eeaf95e41190a496f72b9f2defd7f3be582083e2dd8c4` | `delta-force-yolo26-416-ay1113-e1e6039ab89eabff.engine`，5.57 ms，FP16 Opt5 |
| 640 | `e6d6ae2aec448d4f35c59d619c51892cdcbb994373e09d369fdba5a17cbb7e8f` | `delta-force-yolo26-640-ay1113-e94ad32b902edd0a.engine`，12.31 ms，FP16 Opt3 |

- Windows 评测在 `build/ay-1113-eval/`。保留 `results.json`、`evaluate.py`、四个 `*.predictions.json`、`common-channels.json`、`deployment.json`。本地标注数据在 `dataset/delta-force-online-val/`，有 `README.md`、`manifest.jsonl`、`annotations.coco.json`、`images/`、`labels/`。这些目录默认被 Git 忽略。交给另一台机器时单独传输获准使用的数据。
- 两份源 ONNX 在 Nano 的 `build/ay-1113-deploy/6AY_v26m_1113_416x416.onnx` 和 `build/ay-1113-deploy/6AY_v26m_1113_640x640.onnx`。该目录有 `build-416.log`、`build-640.log`、`paired-*.log`、`sample-validation.json`、`deployment.json`。当前本地 `onnx/` 没有这两份 1113 ONNX，重建或发布时需要把它们作为独立资产处理。
- 上次替换前三份 profile 的备份在 Nano `build/ay-1113-deploy/profiles-before-d3hf1fry/`。前版引擎为 `engine/delta-force-yolo26-416-opt5-215b49434f0fe07d.engine` 和 `engine/delta-force-yolo26-640-17b3c74c5876b576.engine`。用 `deployment.json` 确认备份和模型映射，避免直接回放旧安装脚本。

## 7. 构建、验证和部署

### Windows Python 和 UI

`requirements.txt` 对应 `arena`；`scripts/requirements-pc.txt` 对应 Windows 抓屏。当前 `.venv` 可跑 profile 和控制台单测。抓屏模块依赖 `cv2`、`numpy`、`zstandard`，应使用 `build/tools/pc-capture-venv/Scripts/python.exe`。在干净机器上根据各自 requirements 建独立环境，Node 用于前端逻辑测试。Optional predictor DLL 需要 Windows C++ 编译器，依赖细节见 [PC 捕获说明](docs/pc-input.md)。

```powershell
$cfgPython = '.venv/Scripts/python.exe'
& $cfgPython -m unittest discover -s scripts/test -p 'test_model_profiles.py'
& $cfgPython -m unittest discover -s scripts/test -p 'test_nano_console.py'

$pcPython = 'build/tools/pc-capture-venv/Scripts/python.exe'
foreach ($pattern in @('test_pc416.py','test_pc_codec.py','test_pc_capture_timing.py','test_recoil.py','test_recoil_library.py')) {
    & $pcPython -m unittest discover -s scripts/test -p $pattern
    if ($LASTEXITCODE -ne 0) { throw "Failed: $pattern" }
}
node scripts/test/config_diff_test.js
node scripts/test/recoil_ui_test.js
```

2026-11-26 在上述环境中跑通 profile 31 项、控制台 23 项、抓屏/编码/回弹 42 项、Node 两组。基础 `.venv` 单独跑 `test_pc416.py` 会因缺 `cv2` 报错，同一测试在抓屏环境通过。两组 Node 脚本检查配置合并和曲线输入逻辑。涉及 UI 交互时还要用实际页面验证保存、取消、错误提示和重载后的值。

### arena 控制回归

从仓库根目录使用装有 `requirements.txt` 的 Python 执行下列四组。对照同一输入和指标看匹配、延迟/灵敏度失配、干净/漏检帧、60/120 FPS 差异及发散。上一轮 AY 交付四组均退出 0，日志在 Windows `build/ay-1113-eval/arena-final-*.log`。

```text
python -m arena.eval
python -m arena.integrate
python -m arena.fps_eval
python -m arena.selftest
```

### Nano 原生构建与回放

依赖 `/usr/local/cuda/bin/nvcc`、C++17 编译器、CUDA、TensorRT 10、`pkg-config opencv4`、`libjpeg-turbo8-dev`、`libzstd-dev` 和 zlib 开发库。实机使用 L4T USB 复合设备。源码差异先放到完整、可构建的 staging 项目树，确保脚本使用该树内的源码和配置。两个环境变量仅指定构建输出，`scripts/models.py run` 仍从它所属项目树的 `bin/aimbot` 启动。

```bash
# 在已准备好的 Nano staging 项目根目录执行
AIMBOT_BUILD_DIR="$PWD/build/stage-objects" AIMBOT_BIN_DIR="$PWD/build/stage-bin" bash scripts/compile.sh

# 用 staging 树的候选二进制替换 staging 树 bin/aimbot 后运行以下检查
python3 scripts/models.py list
python3 scripts/models.py check delta-force-yolo26-416
python3 scripts/models.py check delta-force-yolo26-640
python3 scripts/models.py run delta-force --mode sim --video /path/to/local-replay.mp4 --max-frames 150
python3 scripts/test/smoke_four_games.py --video /path/to/local-replay.mp4 --output build/four-games/smoke
```

`compile.sh` 链接后运行控制、标定、手柄、回弹、爆闪和弹道测试。四游戏 smoke 用同一视频确认契约、加载和日志，准确率需要各游戏自己的带标注样本。对任一新构建，先保留现网 `bin/aimbot`、受影响的 JSON、脚本和必要资产，核对现场正在运行的功能，再做定向部署。测试正常后通过控制台重新启动该游戏，核对新 PID、`/proc/<PID>/exe`、进程参数或引擎路径、`ready`、输入/推理 FPS、鼠标透传。Check 和回放均无需操作正在使用的 UDC。

## 8. 排障与回滚

| 症状 | 先核对 |
|---|---|
| 鼠标能动，网页和 SSH 断了 | HID 与 USB 网卡可以独立工作。Windows 查 USB 网卡是否在场、IP 是否掉到 `169.254.*`，分别测试 TCP 22 和 8765。Nano 查 `l4tbr0` 和 L4T device-mode 日志。该现象以前出现过 |
| Windows 完全看不到 Nano | 先确定独立电源、数据线、物理口和 USB 是否枚举。`Get-PnpDevice -PresentOnly` 与系统 USB/PnP 事件按重现时间对照。如果 SSH 和网页均不可达，现场日志要从独立接入或恢复连通后读取 |
| 控制台能开，串流未连接 | 检查已运行游戏和 `capture.source`，Windows 任务状态、前台游戏/2K 客户区、`sender-status.json` 中的 `state`、`recent_errors`。再查 Nano 是否监听 18804 及协商的几何。后台或静态画面可能没有新帧 |
| 帧率低或卡顿 | 分别比较输入 FPS、完成推理 FPS、处理耗时、帧龄 P95、`latest_drops`、`expired`、`crc_errors`、GPU 和温度。运行期数据看 `/api/state` 中当前 PID 的窗口，诊断须注明窗口。对照固定回放、串流和有实体输入三个层次 |
| 换模型后有流无目标 | 先看置信度、类别顺序和 `targets`，再看预处理、帧龄、阵营、跟踪触发和有效输出。现用无畏契约模型没有 `head`，模型名和旧模板不足以判断类别 |
| 修改后网页保存出错 | 查看控制台响应和 `journalctl -u jetson-nano-console`。对照 JSON schema、前端字段和后端白名单。在临时副本复现，再改生产配置 |

```powershell
Get-NetAdapter | Select-Object Name,Status,LinkSpeed,InterfaceDescription
Get-NetIPAddress -AddressFamily IPv4 | Select-Object InterfaceAlias,IPAddress
Test-NetConnection 192.168.55.1 -Port 22
Test-NetConnection 192.168.55.1 -Port 8765
Get-Content 'build/pc-input/sender-status.json' -Raw | ConvertFrom-Json |
    Select-Object state,game,input_size,crop_size,recent_errors
```

```bash
# Nano，按设备自己的时钟查看日志。先用 --list-boots 确认 boot 索引
journalctl --list-boots
journalctl -b -k -n 200 --no-pager
journalctl -b -u nv-l4t-usb-device-mode -u nv-l4t-usb-device-mode-runtime -u jetson-usb-hid-gadget --no-pager
ss -ltn | grep -E ':8765|:18804'
```

### 回滚顺序

1. 记下当前游戏、辅助状态、PID 和客户端串流状态。复制当前配置和二进制到单独备份路径。取上一次已知可用的配置/引擎/二进制组合，与故障发生后的用户设置分开对照，只恢复受影响的字段或文件。
2. 单 profile 由 `scripts/models.py replace` 更新时，可先检查 `.json.bak` 再运行 `python3 scripts/models.py rollback <profile>`。控制台保存也写 `.json.bak`，因此此文件可能已经被后续操作覆盖。AY 1113 三份 profile 的整套基线用专用 `profiles-before-d3hf1fry/`。
3. 恢复后跑 `scripts/models.py check` 和离线回放。用控制台加载已恢复的配置，检查进程和串流。保留失败日志、原始配置和恢复后的差异以便追查。
4. 设备上若保存过整机部署快照（如 `/home/nvidia/projects/snapshots/<snapshot-dir>/`），包含 `nano-deployment.tar`、`nano-host-config.tar`、各自的 `.sha256` 和 `runtime.json`。先校验并查看清单，只有主机层恢复才考虑完整快照。主机配置包按敏感资产保管。一般回退模型无需重启 USB gadget 或整个 Nano。

## 9. 性能口径和仍需跟进的事项

- `processing_ms_p50/p95` 是 Nano 处理阶段的耗时，`source_age_ms_p50/p95` 是带源时间戳的帧到结果年龄。`delay_ms` 是保存给控制链的观测延迟。三者含义各自独立。鼠标出站至游戏画面变化和完整闭环需要独立实测，并注明标定时游戏倍率、DPI、视角、采集方式和实际帧率。
- 932→416、1280→640 会重采样。无损编码保留缩放后的像素。640→640 原像素模式直接保留裁剪区内容。切模式时留意源画面像素、模型输入像素和控制链参考像素的换算。
- APEX 这次样本中，完成推理率低于输入率。要定位瓶颈，应在同一回放对照输入节奏、等待/覆盖和 GPU 计算时间。`--fps 155` 是发送目标值，具体游戏呈现率和模型吞吐需要实测。
- 下一次发布前，先把两端本地差异和需发布的引擎、ONNX、配置逐项审查。当前 AY 1113 尚有本地引擎未跟踪、源模型未入 `onnx/`，本地记录的 `private/main` 落后于设备状态。使用 `git lfs ls-files` 和 `git lfs status` 校验将发布的模型，确认远程是 `private`。发布与本交接文档写入是独立动作。
- Nano 与 Windows 的日历时间差需要在后续维护窗口核对时间同步。若再次出现 USB 断线，保存两侧 boot ID/相对事件时间及网卡重新枚举记录。此次交接采集到正常连通样本，断线根因待下一次有完整现场两侧日志时确认。
- 模型评测主要覆盖静态已标注图片和少量回放，新增类、复杂背景、多人交叉和完整闭环的行为仍需对应样本。切换引擎时按输入规格重新采集代表性片段，单次场景结果按场景记录。

## 10. 按任务查资料

- 项目约束、估计器、控制律、标定和仿真标准读 [AGENTS.md](AGENTS.md) 与 [arena 编写说明](arena/AUTHORING.md)。
- 当前 Nano 界面的行为和参数读 [Nano 控制台](docs/nano-console.md)。早期部署、设备回放和历史对比读 [Nano 部署说明](docs/nano-deployment.md) 与 [Nano 验证记录](docs/nano-verification.md)。其中部分「当前」是当时记录，现场以本文的读取命令为准。
- PC 协议、DXGI、运算拆分和 416 几何读 [PC 输入](docs/pc-input.md)、[PC 准备延迟](docs/pc-preparation-latency.md)、[PC 416 模式](docs/pc-416-mode.md)、[PC 重新标定](docs/pc-recalibration.md)。
- 模型标签和特定数据读 [三角洲 YOLO26](docs/yolo26-deployment.md) 与 [CS2/APEX 模型](docs/cs2-apex-supplied-models.md)。行为、参数及限制读 [追踪](docs/fast-target-tracking.md)、[控制调参](docs/control-tuning.md)、[回弹](docs/recoil-model.md)、[自动开火](docs/auto-fire-design.md)。
- USB 和散热读 [USB 身份与恢复](docs/usb-identity.md)、[Nano 散热](docs/nano-cooling.md)。`.plan/`、`build/`、`dataset/` 的旧实验属于本机证据。按时间查到记录后，先确认其 profile、设备、分辨率和采样方法，再采用结论。
