# 高速目标关联

`tracking.fast_association: true` 对应 `--fast-association`，适用于检测框较小、
相邻帧不再相交的单目标。三角洲 YOLO26m 640 配置启用此项；缺省为关闭。
控制台的“高速单目标恢复”可切换，保存并应用后生效。

## 行为和边界

严格同类别 IoU 关联优先。关联失败时，只考虑圈内、同类别、可达的真实检测框。
每轴可达范围为 `max_v × 时间差 + 两框半尺寸之和`，使用已有的 `-x` 上限，
当前为 2000 源像素/秒。该量限制关联范围，不代表测得的敌人最大速度。

单个跳跃框仅作为待确认观测；第三次观测需与前两次推导的匀速轨迹相交，且
速度满足每轴上限。已得到连续一致观测时，局部速度可用于随后关联。
这些速度只参与框匹配，不替代控制器估计器，也不生成不存在的检测结果。
无框时输出仍无效；跨缺口恢复会重置控制器的预测状态。

同一次触发期间，只要见过多个圈内同类别候选，就关闭扩展恢复，持续使用严格
关联，直到触发状态解除。身份保留超时不会清除此多人标记。它避免将宽松范围
用于相邻人或交叉轨迹；多人跟踪的既有歧义仍然存在。未同时出现的相似人物替换
也无法仅凭几何框可靠区分。此功能不提供身份识别保证。

框宽小于每帧位移时，严格 IoU 容易停选。50 FPS 下两次新观测相隔约 20 ms，
从已有框到第三次确认通常需约 40 ms；已有局部速度时可直接匹配下一框。
这与 200 ms 身份保留期不同，也不是实际端到端延迟的测量值。
检测漏框、突然转向、超出速度边界或多人场景仍可停选。

保留设置：640 原像素中心裁剪、1080p50 MJPG、FOV300、置信度 .35、
头部最大下移 5px/小头门槛 12px、AI 仅开镜、灵敏度 194/191。
控制响应配置独立于关联功能，当前值及偏差取舍见
[运行配置](yolo26-deployment.md)。延迟配置 78.2 ms 为估计，未重新标定。
鼠标读取、USB 透传、控制律和估计器均不属于此关联功能。

## 验证

Nano 原生编译并运行 control/pad/calib 三套测试；其中高速关联断言 29 项。
Python profile 测试 17 项、console 测试 9 项通过，前端 JavaScript 语法通过。
控制台开关做了 API/配置测试；页面外观没有完成浏览器目视核对。

合成比较使用部署前的冻结 `target_lock.h`，共 86400 帧：50 FPS，框宽
6/10/16px，速度 250/500/1000/1500/2000px/s，漏检 0/12%，噪声 .5px，
静止/移动相机，种子 1/2/3。零外部速度隔离速度尚未建立的情形；oracle
外部速度作为已知真实速度的边界情况，均不等同于实际控制器输入。

| 轨迹 / 外部速度 | 帧数 | 基线正确选中 | 启用后正确选中 | 两者选择不同的帧 |
|---|---:|---:|---:|---:|
| 单目标 / 零 | 14400 | 4030 | 11350 | 7832 |
| 单目标 / oracle | 14400 | 11968 | 12066 | 1158 |
| 静止邻居 / 零 | 14400 | 1224 | 1224 | 0 |
| 静止邻居 / oracle | 14400 | 10949 | 10949 | 0 |
| 平行邻居 / 零 | 14400 | 3465 | 3465 | 0 |
| 平行邻居 / oracle | 14400 | 10890 | 10890 | 0 |

单目标两组各有 13590 帧目标观测，启用后总量提高，但并非所有单帧都更好。
多人组的已有错误身份选择仍在；这里只证明这些固定测试中没有增加选择差异，
不能宣称实战零换人或识别准确率提高。

6181 帧现有 scalar 记录回放：两者外部速度都设为零，基线选中 73 帧，启用后
82 帧，没有丢失基线选中帧。这不是完整控制闭环回放；没有逐帧图片/身份真值，
新增 9 帧是否为同一个人尚未验证。

24 帧无损录像 SIM：部署基线、缺省开关、启用开关的检测框和目标类别一致。
其他四个旧模型配置各 10 帧 SIM 通过。SIM 未触发鼠标输出，关联状态机另由
原生断言与合成输入覆盖。共享控制律 arena.selftest/eval/integrate/fps_eval
运行通过；eval matched114.66、worst125.12、FPS差1.9%，integrate123.62。
这些共享 arena 场景不调用 C++ 关联器，不能代替上面的关联测试。

原始报告和日志位于 Nano `build/fast-target/`，包括 `synthetic.json`、
`scalar-replay.json`、`build-final.log`、`arena-*.log` 和录像检测结果。
二进制 SHA256：`78bb4f6f4b653441b851e194d53ebd5b99f2c27bd8adec8554eecc984fc0e4f2`。
运行时开关和配置经 API、进程参数核对一致；8 个日志窗口为 49–50 FPS，
重启计数 0。其他当前配置字段与启用前快照相同，引擎哈希保持一致。

复现独立关联测试及合成比较（Nano 项目目录）：

```sh
g++ -O2 -std=c++17 -Isrc -Iscripts/test scripts/test/target_lock_replay.cpp -o build/fast-target/matcher
build/fast-target/matcher --selftest
g++ -O2 -std=c++17 -Isrc -Iscripts/test -DBASELINE_HEADER=\"$(pwd)/build/fast-target/before/target_lock.h\" scripts/test/target_lock_replay.cpp -o build/fast-target/matcher-compare
python3 scripts/test/evaluate_fast_association.py --binary build/fast-target/matcher-compare --output build/fast-target/synthetic.json
python3 -m unittest discover -s scripts/test -p test_model_profiles.py
python3 -m unittest discover -s scripts/test -p test_nano_console.py
python3 -m arena.selftest
python3 -m arena.eval ff_pi_acc
python3 -m arena.integrate ff_pi_acc
python3 -m arena.fps_eval ff_pi_acc
```

## 回退

控制台取消“高速单目标恢复”并保存应用，即使用严格关联。无需更换模型或 USB
设置。配置和原生 CLI 都支持缺省关闭，其他游戏保持缺省。

完整回退需同时恢复二进制和配置，避免向不支持此开关的二进制传参。
Nano `build/fast-target/before/` 保存二进制、配置及有关源文件；Windows
`build/fast-target/before-activation.json` 保存启用前的三角洲当前配置。
不要用模型切换替代二进制回退。
