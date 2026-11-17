# Nano 风扇与散热

## 网页控制

设备控制台顶部的「风扇模式」显示系统实际使用的曲线和可读转速。
静音温控对应 `quiet`，散热温控对应 `cool`，全速对应设备已有的 `full`。
选择后点「应用风扇模式」。控制台通过 jtop 切换，并从 `nvfancontrol` 回读确认。
模式保存在设备上，适用于所有游戏。风扇切换独立于游戏服务和配置保存。

## 设备配置

设备使用 JetPack R36.4.3、MAXN_SUPER，GPU 允许 DVFS 306–1020MHz；
CPU governor 为 schedutil，未锁满频。实时视频保持 1080p50 MJPG、640 模型。
降温优先恢复自动风扇控制，不通过减少识别帧率、改变模型或提高延迟来换取。

## 风扇控制归属

`nvfancontrol.service` 已启用并运行，选用用户要求的 `full`、`cont`、`close_loop`。
`full` 曲线在 TMARGIN0 和105 两端均请求 PWM255/RPM6000，中间保持相同值。
原 quiet/cool 曲线保留，`FAN_DEFAULT_PROFILE full` 为当前默认。
风扇目标来自 `/etc/nvfancontrol.conf` 的温度映射；该配置使用 TMARGIN，
表中的温度不是直接的 GPU 摄氏读数。参考
[NVIDIA 风扇管理说明](https://docs.nvidia.com/jetson/archives/r36.4.3/DeveloperGuide/SD/PlatformPowerAndPerformance/JetsonOrinNanoSeriesJetsonOrinNxSeriesAndJetsonAgxOrinSeries.html)。

jtop 的 `pwmfan` profile 保存为 `full`，配置在 `/usr/local/jtop/config.json`。
它与系统风扇管理保持一致。直接停止 nvfancontrol 并写入手动PWM可能被内核
风扇策略覆盖，因此不用于持续全速。jtop 添加曲线后需重新加载定义；其服务
启动与 IPC 就绪不是同一个时刻，验证程序须等待连接就绪。

`jetson-fan-pwm.service` 已禁用并停止。它是开机写入固定 PWM150 的 oneshot，
不应与自动温控竞争。jtop 服务、游戏服务和 USB 服务继续运行。
没有改变 nvpmodel、时钟上限、模型、控制参数或视频格式。

## 测量

调整前快照：GPU74.187℃、CPU71.843℃、输入功率16.097W；风扇 manual，
快照转速4399RPM，另外的短时查询曾读到2129RPM。不能把单点转速作为全程恒值。
`nvfancontrol` 未运行。启用自动温控后，风扇可升至约5750RPM，并随温度变化。
30秒采样点读到 GPU69.562℃、CPU66.812℃、风扇5548RPM、50FPS。

cool 采样文件位于 Nano `build/thermal-tuning/cool-samples.jsonl`，后段包含风扇
策略切换，不应把整段汇总作为恒定 cool 模式结果。全速模式的独立验证文件为
`full-fan-summary.json`，记录 PWM255、约5700–5800RPM 和 FPS。
温度受环境和负载影响，
这些运行数据不是任意环境下的温度保证。风扇提高转速会增加噪声，降温并非等价于
同等幅度的计算功耗下降。

通过当前进程 PID、全部 profile 哈希、FPS 和服务状态核验性能路径。
启动配置已保存；没有为验证而重启整台设备。

## 备份和回退

Nano `build/thermal-tuning/before.json` 保存风扇、温度、功率、游戏进程及 profile
哈希；`before/` 保存 `/etc/nvfancontrol.conf`、风扇状态缓存、jtop配置、固定PWM
服务文件，具体原路径和备份路径见 `before.json.files`。

全速曲线添加前的 nvfancontrol/jtop 配置分别保存为同目录
`before-full-nvfancontrol.conf`、`before-full-jtop.json`。
如需改回随温度调速，可通过 jtop 将风扇 profile 选择为 `cool`，原曲线仍可用。
如需恢复手动风扇策略，可通过 jtop 选择快照中的 `manual` profile，并恢复快照
中的风扇速度；这会停止自动温控。原 `jetson-fan-pwm.service` 为 enabled/active，
可按 `before.json.units` 恢复。不要在自动温控运行时直接向 PWM 写入固定值。
