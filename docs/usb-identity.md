# 雷蛇设备名称与VID/PID

按用户最后限定的范围，现有Nano USB复合设备名称/身份为：

- Manufacturer：Razer
- Product：Razer Basilisk V3
- VID：1532
- PID：0099

序列号、现有鼠标报告格式、复合USB网络和配置接口保持。Windows实际枚举硬件ID包含 `VID_1532&PID_0099`，鼠标为MI_07的HID兼容鼠标、Status=OK；UsbNcm网络接口Status=OK，SSH与控制台仍可访问。Windows通用鼠标类的友好名称可能仍显示“HID-compliant mouse”，设备产品字符串和硬件ID已改变。此方案没有新增第二个鼠标设备。

**雷云功能协议尚未适配。** Windows为某些接口匹配雷蛇驱动后出现Error，因为当前ACM/网络等复合接口布局与真正Basilisk V3不同。现有f_hid的GET_REPORT返回空报告，没有转发真实雷蛇配置请求；仅名称/VID/PID不能证明雷云可用。未禁用驱动签名或修改Windows驱动，没有安装或启用VirtualHere；用户已取消双鼠标路线。

`scripts/usb_identity.py apply` 的修改先备份原描述符和运行参数，并启动独立180秒恢复计时器；Windows枚举与网络检查成功后，已调用confirm取消恢复。原始备份 `build/usb-identity/original.json`，请不要公开其中硬件序列号/参数。

开机应用由 `jetson-usb-identity.service` 完成，在既有L4T/HID服务之后执行；身份相同则不重新枚举，已有辅助进程运行时拒绝引导重配。该开机路径已安装、启用，并在当前身份下执行检查，未为测试重启机器。重新枚举期间Windows重置端点使辅助服务短暂重启一次，随后恢复50FPS。

恢复原NVIDIA名称与VID/PID，并禁用这条身份开机规则：

```bash
sudo python3 /home/nvidia/projects/Jetson-aimbot/scripts/usb_identity.py restore
```

恢复会重新枚举USB，网络和鼠标短暂断开。工具会按保存的原参数重新启动辅助进程；不要在固件更新或文件传输时操作。

真实Basilisk V3的灵敏度扳机使用独立板载按键槽`0x0F`。当前活动板载配置1及实时镜像0将该槽绑定为普通左键（功能块`01 01 01 00 00 00 00`）。侧键5仍保持自身功能，Nano程序没有侧键5到左键的软件映射。读取其他12个按键槽、1600×1600 DPI、1000Hz回报率和活动配置均与写入前一致；实际点击和拖动仍需操作者验证。槽位/编码参考[OpenSnek协议说明](https://github.com/gh123man/OpenSnek/blob/main/docs/protocol/USB_PROTOCOL.md)。这项配置操作直接访问Nano上的真实USB设备，不依赖Windows雷云识别虚拟设备。

设备配置工具为Nano上的`build/razer-usb-probe.py`，默认只读；`--set-clutch-left`只改活动配置1及镜像0的扳机槽，并备份、回读、校验其他按键/DPI/回报率，失败则恢复。USB控制接口3仅在操作期间临时占用，鼠标输入接口0保持运行。它仅适用于当前确认的1532:0099与活动配置1，不会覆盖其他板载配置。

扳机原绑定备份为`build/razer-clutch-before-1793778117769384512.json`（400DPI灵敏度扳机）。仅恢复这个扳机：

```bash
cd /home/nvidia/projects/Jetson-aimbot
sudo python3 build/razer-usb-probe.py --restore-clutch build/razer-clutch-before-1793778117769384512.json
```

物理左键槽`0x01`的普通层使用默认左键功能块`01 01 01 00 00 00 00`。
`build/razer-left-restore.py --set-left-default`只写活动板载配置1及实时镜像0的这个槽位，
先备份，再回读全部13个受检查按键槽；其他12个槽位、DPI、回报率及活动配置必须保持一致。
灵敏度扳机槽`0x0F`的左键绑定独立保留。左键修改前配置保存在
`build/razer-left-before-1793809614029432448.json`，恢复工具默认只读，
`--restore-left <备份文件>`仅恢复备份内的物理左键槽位。
