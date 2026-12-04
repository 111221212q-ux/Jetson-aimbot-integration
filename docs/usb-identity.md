# USB 身份策略

## 默认身份

Nano 的 USB 复合设备默认保持 L4T 镜像出厂身份。`scripts/usb_identity.py` 的 `boot` 动作在开机时
把身份恢复为 `build/usb-identity/original.json` 记录的备份值，不再每次开机写入厂商身份。

出厂身份是最不显眼的选择：主机从一块开发板上看到的就是它，接口组成与产品声明一致，不会出现
"声称是某产品、接口却对不上"的驱动错误。

写入厂商身份是一次关于具体产品的声明。本设备的复合接口包含网络与配置通道；当接口布局无法与
被声明的产品一致时，主机会为那些接口匹配厂商驱动并报错，这个错误本身比没有声明更容易被识别。
因此默认不声明。

## 写入厂商身份（可选）

```bash
sudo python3 scripts/usb_identity.py apply --identity razer
```

写入会先备份原描述符与运行参数，并启动独立 180 秒恢复计时器。主机侧确认枚举与网络正常后：

```bash
sudo python3 scripts/usb_identity.py confirm
```

未确认则计时器到时自动恢复备份身份。恢复出厂身份并停用开机规则：

```bash
sudo python3 scripts/usb_identity.py restore
```

## 已记录的厂商身份行为

以下记录对应 `--identity razer`（1532:0099 / Razer Basilisk V3）这一条可选路径，用于说明它的
实际代价；默认部署不使用它。

Windows 枚举硬件 ID 包含 `VID_1532&PID_0099`，鼠标为 MI_07 的 HID 兼容鼠标、Status=OK；
UsbNcm 网络接口 Status=OK，SSH 与控制台仍可访问。Windows 通用鼠标类的友好名称可能仍显示
"HID-compliant mouse"，设备产品字符串和硬件 ID 已改变。此方案没有新增第二个鼠标设备。

**厂商功能协议尚未适配。** Windows 为某些接口匹配雷蛇驱动后出现 Error，因为当前 ACM/网络等
复合接口布局与真正 Basilisk V3 不同。现有 f_hid 的 GET_REPORT 返回空报告，没有转发真实雷蛇
配置请求；仅名称/VID/PID 不能证明雷云可用。未禁用驱动签名或修改 Windows 驱动，没有安装或
启用 VirtualHere；双鼠标路线已取消。

开机应用由 `jetson-usb-identity.service` 完成，在既有 L4T/HID 服务之后执行；身份相同则不重新
枚举，已有辅助进程运行时拒绝引导重配。重新枚举期间 Windows 重置端点使辅助服务短暂重启一次，
随后恢复 50FPS。

原始备份 `build/usb-identity/original.json`，请不要公开其中硬件序列号/参数。

恢复会重新枚举USB，网络和鼠标短暂断开。工具会按保存的原参数重新启动辅助进程；不要在固件更新或文件传输时操作。

真实Basilisk V3的灵敏度扳机使用独立板载按键槽`0x0F`。当前活动板载配置1及实时镜像0将该槽绑定为普通左键（功能块`01 01 01 00 00 00 00`）。侧键5仍保持自身功能，Nano程序没有侧键5到左键的软件映射。读取其他12个按键槽、1600×1600 DPI、1000Hz回报率和活动配置均与写入前一致；实际点击和拖动仍需操作者验证。槽位/编码参考[OpenSnek协议说明](https://github.com/gh123man/OpenSnek/blob/main/docs/protocol/USB_PROTOCOL.md)。这项配置操作直接访问Nano上的真实USB设备，不依赖Windows雷云识别虚拟设备。

设备配置工具为Nano上的`build/razer-usb-probe.py`，默认只读；`--set-clutch-left`只改活动配置1及镜像0的扳机槽，并备份、回读、校验其他按键/DPI/回报率，失败则恢复。USB控制接口3仅在操作期间临时占用，鼠标输入接口0保持运行。它仅适用于当前确认的1532:0099与活动配置1，不会覆盖其他板载配置。

扳机原绑定备份为 `build/razer-clutch-before-<timestamp>.json`（400DPI灵敏度扳机）。仅恢复这个扳机：

```bash
cd /home/nvidia/projects/Jetson-aimbot
sudo python3 build/razer-usb-probe.py --restore-clutch build/razer-clutch-before-<timestamp>.json
```

物理左键槽`0x01`的普通层使用默认左键功能块`01 01 01 00 00 00 00`。
`build/razer-left-restore.py --set-left-default`只写活动板载配置1及实时镜像0的这个槽位，
先备份，再回读全部13个受检查按键槽；其他12个槽位、DPI、回报率及活动配置必须保持一致。
灵敏度扳机槽`0x0F`的左键绑定独立保留。左键修改前配置保存在
`build/razer-left-before-<timestamp>.json`，恢复工具默认只读，
`--restore-left <备份文件>`仅恢复备份内的物理左键槽位。

## raw_gadget 鼠标身份 (`-M hid`)

`src/io/hid_mouse.cu` 的独立鼠标设备使用内核通用 gadget ID `1d6b:0104`、`bcdUSB 0x0200`、
`bMaxPower` 100mA、端点 `bInterval=1`（高速微帧，1 ms 取走一次）。鼠标在每台主机上都按
HID 类绑定，厂商 ID 不携带信息，因此该设备在主机的鼠标设备列表里就是一个 HID 兼容鼠标。

设备不提供序列号（`iSerialNumber=0`）：常见有线鼠标不带序列号，而一个固定编号会让每台
部署设备在主机侧互相可关联。字符串表只保留 `Generic` / `USB Mouse`。

厂商 ID 本身仍是可读特征。把 `idVendor/idProduct` 换成一台常见有线光学鼠标的产品对
（例如 `046d:c077`）可以去掉这一层，代价是主机重新匹配一次 HID 驱动、指针速度与加速度
设置可能复位，且必须在一台实机上确认枚举与指针行为后才能部署。这个替换不改变报告格式、
端点参数或控制链，与标定无关。

验证（Nano，替换后）：

```bash
lsusb -d 046d:c077 -v 2>/dev/null | grep -E 'iSerial|idVendor|idProduct'   # 无 iSerial 行
dmesg | tail -n 40                                                        # 一次枚举，无重复重连
```

Windows 侧确认设备管理器出现该产品名、鼠标可动、控制台 `GET /api/state` 的输入帧率不变。
