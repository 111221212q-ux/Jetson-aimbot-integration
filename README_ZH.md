# Jetson-aimbot Integration

<p align="center">
  <b><a href="README.md">English</a> | 简体中文</b>
</p>

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Platform: Jetson Orin Nano](https://img.shields.io/badge/Platform-Jetson%20Orin%20Nano-76B900.svg)](https://developer.nvidia.com/embedded/jetson-orin)
[![TensorRT 10](https://img.shields.io/badge/TensorRT-10.3%20INT8%20%2B%20CUDA%20Graph-76B900.svg)](docs/nano-deployment.md)

运行在 **NVIDIA Jetson Orin Nano** 上的低延迟视觉推理、延迟感知闭环控制与 USB HID 鼠标透传/融合集成方案。提供浏览器图形控制台、四款 FPS 游戏配置与独立参数槽（三角洲行动、CS2、APEX、无畏契约）、三路采集输入（PC 原生 DXGI / OBS 240Hz 中心裁剪 UDP 硬解 / USB 采集卡）、一键闭环自动标定及 `arena` 控制律仿真基准。

> **上游致谢与开源协议**：本项目基于 [Horanzy/Jetson-aimbot](https://github.com/Horanzy/Jetson-aimbot) 的控制律、自动标定、USB `raw_gadget` 与 `arena` 框架扩展而来；本仓库新增的 Jetson Orin Nano 控制台、三路采集管线、模型管理、武器弹道与测试代码采用 [MIT License](LICENSE) 开源。仅限本地学习、嵌入式实时视觉与控制律研究及离线/靶场测试使用。

---

## 系统架构

```mermaid
flowchart LR
    subgraph PC["Windows 主机（任选其一）"]
        A1["PC 原生 DXGI 抓屏\n中心裁剪无损直传 · :18804"]
        A2["OBS Studio 240Hz\n中心 416x416 NVENC ULL · UDP :18805"]
        A3["HDMI 环出 + USB 采集卡\nUVC 1080p240 MJPG / 120Hz NV12"]
    end

    subgraph NANO["Jetson Orin Nano (TensorRT 10 + CUDA Graph)"]
        B1["零排队收帧与硬解\nPC 无损解码 / NVDEC NV12 / MJPG ROI"]
        B2["CUDA 预处理 + TensorRT INT8\np50 = 4.84 ms · 206 FPS"]
        B3["Alpha-Beta 目标跟踪\n+ ff_pi_acc 延迟感知控制律"]
        B4["1 kHz USB raw_gadget HID\n与实体鼠标无缝融合透传"]
        B5["Web 控制台 :8765\n切换输入源 / 模型 / 压枪 / 标定"]
    end

    A1 --> B1
    A2 --> B1
    A3 --> B1
    B1 --> B2 --> B3 --> B4
    B5 -. "配置与实时监控" .- B2
    B5 -. "参数热更新与双侧键标定" .- B3
```

---

## 三路采集实测对比

支持在同一套 TensorRT + CUDA Graph + `ff_pi_acc` 控制链上按游戏自由切换三种输入源；每种输入源拥有独立的标定延迟与速度参数槽（`source_tuning`），切换互不覆盖：

| 采集方式 | 工作原理 | 实测通道延迟（Orin Nano 8GB + Apex 416 INT8） | 实测推理耗时 / 帧率 | 适用场景 |
|---|---|---|---|---|
| **PC 原生 DXGI (`pc`)** | Windows 系统级 DXGI 桌面复制裁剪中心区域，无损编码经 USB 私有网口 (`192.168.55.1:18804`) 传输 | **`12.4 ms`**（MAD `0.2 ms`），运行态总延迟 `17.3 ms` | `p50 = 4.86 ms` / `~170–205 FPS` | 追求物理极限最低延迟，不依赖采集卡 |
| **OBS 中心推流 (`obs`)** | Windows OBS 显示器采集只裁中心 `416×416` / `640×640`，经 NVENC H.264/H.265 + MPEG-TS UDP (`192.168.55.1:18805`) 发给 Nano NVDEC 零排队硬解 | **`25.5 ms`**（240Hz 推流），运行态总延迟 `30.3 ms` | `p50 = 4.84 ms` / **`206 FPS`** | 偏好用官方 OBS 推流、无需采集卡且延迟低于普通采集卡 |
| **USB 采集卡 (`camera`)** | 物理 HDMI 环出 → UVC 采集卡（支持自动探测 240Hz MJPG / 120Hz NV12 / 局部 ROI 解码） | **`~26–27 ms`**（1080p240 MJPG），运行态总延迟 `31.5 ms` | `p50 ≈ 5 ms` / `~200 FPS` | 主机侧完全零软件运行 |

> 注：以上数据均为同一台实机（2K 240Hz 独占全屏 + Orin Nano 8GB + `apex-yolo26m-416-int8`）下的双侧键闭环自动标定实测值；不同显示器、分辨率与引擎会有差异，部署后请在本机靶场长按双侧键 5 秒自动标定。

其他已集成能力：
- **Nano 浏览器控制台**（`http://192.168.55.1:8765/`）：四游戏与多模型变体切换、三路采集源切换与实时管线监控、压枪曲线与下坠补偿、自动开火（含 CS2/瓦罗兰特开火前下蹲）、瓦罗兰特拟人运动与扫射切身体中心模式、风扇温控、一键关机。
- **双侧键闭环自动标定**：自动实测通道延迟与 XY 逐轴灵敏度并持久写回当前采集源槽位。
- **USB 身份与鼠标透传**：默认保持 L4T 出厂复合设备身份，无流或停用辅助时鼠标原样低延迟透传；可选身份策略见 [docs/usb-identity.md](docs/usb-identity.md)。

---

## 快速开始（Jetson Orin Nano）

### 1. 克隆源码并从 GitHub Releases 下载模型

模型资产通过 GitHub Releases 分发（无需 Git LFS，公开仓库 Releases 下载不限流量）：

```bash
git clone https://github.com/111221212q-ux/Jetson-aimbot-integration.git
cd Jetson-aimbot-integration

# 1) 推荐：下载四款游戏预编译 TensorRT 10.3 引擎精简包（约 82 MB，适用于 Jetson Orin Nano）
python3 scripts/download_models.py --pack recommended

# 2) 可选：下载 ONNX 源模型（约 101 MB，供其他设备/TensorRT 版本自行 trtexec 重建）
python3 scripts/download_models.py --pack onnx

# 3) 可选：下载全部 FP16/INT8/旧版引擎变体（约 877 MB）
python3 scripts/download_models.py --pack all
```

也可以直接前往 [GitHub Releases (`models-v1`)](https://github.com/111221212q-ux/Jetson-aimbot-integration/releases/tag/models-v1) 手动下载压缩包并解压到仓库根目录。

- `engine/`：预编译 TensorRT 引擎（绑定 GPU 与 TensorRT 10.3 / JetPack R36.4 环境）。
- `onnx/`：跨设备通用的 ONNX 源模型；若目标设备 TensorRT 版本不同，可用 `scripts/convert.sh` 重建并经 `scripts/models.py replace` 替换，见 [docs/nano-deployment.md](docs/nano-deployment.md#替换模型接口)。
- `profiles/`：游戏与模型变体配置，可用 `python3 scripts/models.py list` 和 `check <profile>` 校验契约。

### 2. 在 Nano 上编译并启动图形控制台

需要 JetPack R36（CUDA、TensorRT 10、OpenCV 4、GStreamer、`libjpeg-turbo8-dev`、`libzstd-dev`）：

```bash
bash scripts/compile.sh
python3 scripts/models.py list
python3 scripts/models.py check delta-force

# 前台直接启动控制台（或按下方模板安装 systemd 开机自启）
sudo python3 webui/nano_server.py
```

安装为开机自启服务（模板位于 [webui/deploy/jetson-nano-console.service.example](webui/deploy/jetson-nano-console.service.example)）：

```bash
sudo cp webui/deploy/jetson-nano-console.service.example /etc/systemd/system/jetson-nano-console.service
sudo systemctl daemon-reload
sudo systemctl enable --now jetson-nano-console.service
```

启动后在 Windows 浏览器访问 `http://192.168.55.1:8765/` 即可完成全部配置与切换，详细说明见 [docs/nano-console.md](docs/nano-console.md)。

---

## OBS 240Hz 中心裁剪低延迟推流指南

以 `416×416` 模型为例，通过 OBS Studio 向 Nano 低延迟推流：

1. **视频（设置 → 视频）**：基础（画布）分辨率 `416x416`、输出（缩放）分辨率 `416x416`、帧率改「分数帧率」`240 / 1`（或整数帧率 `120`）。
2. **来源**：添加「显示器采集（DXGI 桌面复制）」，取消「捕获鼠标指针」，右键来源执行 **「变换 → 重置变换」→「变换 → 居中到屏幕」**（保持 1:1 原始像素裁剪中心准星区域，不要缩放）。
3. **输出（高级 → 录像 → 自定义输出 FFmpeg → 输出到 URL）**：
   - URL：`udp://192.168.55.1:18805?pkt_size=1316`
   - 容器格式：`mpegts`，**混流器设置**：`flush_packets=1 muxdelay=0 muxpreload=0`
   - 视频码率：`25000 Kbps`，关键帧间隔：`60`（120Hz 用 `18000` / `30`），取消所有音轨
   - 视频编码器：`h264_nvenc`，**编码器设置**：`preset=p1 tune=ull zerolatency=1 bf=0 rc=cbr delay=0 rc-lookahead=0`
4. **启动**：在 Nano 控制台将游戏采集源切换为 **「OBS 中心推流（UDP 硬解）」** 并点「保存并应用」，在 OBS 主界面点 **「开始录制」**，随后进靶场长按鼠标双侧键 5 秒自动标定即可。

---

## Windows PC 原生抓屏（USB 免安装便携包）

沿用已配置好的 Jetson Orin Nano 时，新 Windows 电脑无需安装 Python、Git 或编译环境：

1. 给 Nano 接上独立电源并用 USB 数据线接入电脑，鼠标透传立即生效。
2. 浏览器打开 `http://192.168.55.1:8765/`，点击 **下载电脑端便携包**（经 USB 局域网下载 `display-link.zip`，约 22 MB，含独立 Python 运行时、状态面板与预编译 SSSE3 加速库）。
3. 解压后按需双击 `1-临时启动.bat`、`2-安装开机自启.bat`、`3-连接诊断.bat` 或 `5-卸载开机自启.bat`。
4. 如桌面分辨率不是 `2560×1440`，在控制台切换桌面分辨率并点击「保存并应用」即可自动跟随。

开发机重新打包便携包：`python scripts/build_pc_portable.py`（输出 `build/pc-portable/display-link.zip`）。

---

## 文档索引

- 控制台与参数说明：[docs/nano-console.md](docs/nano-console.md)
- 部署与模型替换：[docs/nano-deployment.md](docs/nano-deployment.md)
- PC 抓屏协议与 416 几何：[docs/pc-input.md](docs/pc-input.md) · [docs/pc-416-mode.md](docs/pc-416-mode.md)
- 管线延迟与控制调参：[docs/pipeline-latency.md](docs/pipeline-latency.md) · [docs/control-tuning.md](docs/control-tuning.md)
- USB 身份策略与维护手册：[docs/usb-identity.md](docs/usb-identity.md) · [HANDOFF.md](HANDOFF.md)
- 底层英文架构与 `arena` 仿真文档：[README.md](README.md#technical-reference-upstream-core-architecture)
