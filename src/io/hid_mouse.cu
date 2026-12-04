// ============================================================================
//  hid_mouse.cu — hid_mouse.h 的实现: evdev 事件解析 (REL_*/BTN_* 累积),
//    /dev/input/by-id 设备名匹配, 独占读取循环 (持续硬错误停机);
//    USB 鼠标身份 (设备/配置/报告描述符) 与 9 字节 HID 报文组装 — 组装后经
//    overlay 回调把控制拍的 counts 合成进位移字节, 提交报告槽。
// ============================================================================

#include "io/hid_mouse.h"
#include "io/tagged_hid_motion.h"

#include <algorithm>
#include <cctype>
#include <cerrno>
#include <cstdio>
#include <iostream>
#include <thread>
#include <vector>
#include <map>
#include <memory>

#include <fcntl.h>
#include <fstream>
#include <filesystem>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <linux/hid.h>                 // HID_DT_HID / HID_DT_REPORT (配置节里的类描述符类型值)
#include <linux/input.h>
#include <poll.h>
#include <sys/ioctl.h>
#include <unistd.h>

void extract_and_clear(MouseState& s, int16_t& x, int16_t& y,
                       int8_t& w, int8_t& hw, uint16_t& btns) {
    std::lock_guard<std::mutex> lk(s.mtx);
    x=(int16_t)std::clamp(s.rel_x,-32768,32767);
    y=(int16_t)std::clamp(s.rel_y,-32768,32767);
    w=(int8_t)std::clamp(s.rel_wheel,-128,127);
    hw=(int8_t)std::clamp(s.rel_hwheel,-128,127);
    btns=s.buttons;
    s.rel_x=s.rel_y=s.rel_wheel=s.rel_hwheel=0;
}

// 候选节点 = /dev/input/by-id 下全部 *-event-mouse 软链 (排序后逐个报告, 顺序
//   确定、与目录读取顺序无关)。
static std::vector<std::string> mouse_candidates() {
    std::vector<std::string> v;
    std::string cmd = std::string("find ") + DEV_SEARCH_PATH
                    + " -name '*-event-mouse' -print 2>/dev/null";
    FILE* fp=popen(cmd.c_str(),"r");
    if (!fp) return v;
    char buf[512];
    while (fgets(buf,sizeof(buf),fp)) {
        std::string r=buf; if(!r.empty()&&r.back()=='\n') r.pop_back();
        if (!r.empty()) v.push_back(r);
    }
    pclose(fp);
    std::sort(v.begin(),v.end());
    return v;
}

std::string find_mouse_device(const std::string& kw) {
    if (!kw.empty() && kw.front()=='/') return access(kw.c_str(),R_OK)==0?kw:"";
    std::vector<std::string> avail=mouse_candidates();
    if (kw.empty()) {
        if (avail.empty()) {
            std::cerr<<"❌ 鼠标: "<<DEV_SEARCH_PATH<<" 下没有 *-event-mouse 节点\n";
            return {};
        }
        return avail.front();                       // 字典序首个 (确定性)
    }
    std::string k=kw;
    std::transform(k.begin(),k.end(),k.begin(),
                   [](unsigned char c){ return std::tolower(c); });
    std::vector<std::string> hits;
    for (auto& a:avail) {
        std::string low=a;
        std::transform(low.begin(),low.end(),low.begin(),
                       [](unsigned char c){ return std::tolower(c); });
        if (low.find(k)!=std::string::npos) hits.push_back(a);
    }
    if (hits.size()==1) return hits[0];
    std::cerr<<"❌ 鼠标 \""<<kw<<"\" "<<(hits.empty()?"没有匹配":"匹配到多个")
             <<" — 可选 "<<avail.size()<<" 个 by-id 鼠标节点:\n";
    for (auto& a:avail) std::cerr<<"   "<<a<<"\n";
    std::cerr<<"   用 -D <子串> 指定到唯一设备\n";
    return {};
}

namespace {
// A relative mouse needs both axes and a left button. Keyboard-only and
// absolute-position devices are not compatible with this relative HID path.
bool relative_mouse(int fd) {
    uint8_t rel[(REL_MAX+8)/8]={},keys[(KEY_MAX+8)/8]={};
    if (ioctl(fd,EVIOCGBIT(EV_REL,sizeof(rel)),rel)<0 ||
        ioctl(fd,EVIOCGBIT(EV_KEY,sizeof(keys)),keys)<0) return false;
    return (rel[REL_X/8]&(1<<(REL_X%8))) && (rel[REL_Y/8]&(1<<(REL_Y%8))) &&
           (keys[BTN_LEFT/8]&(1<<(BTN_LEFT%8)));
}

uint16_t mouse_buttons(int fd) {
    uint8_t keys[(KEY_MAX+8)/8]={};
    if (ioctl(fd,EVIOCGKEY(sizeof(keys)),keys)<0) return 0;
    uint16_t value=0;
    for (int c=BTN_LEFT;c<=BTN_TASK;++c)
        if (keys[c/8]&(1<<(c%8))) value|=1<<(c-BTN_LEFT);
    return value;
}

struct AutoMouse {
    int fd;
    ino_t inode;
    std::atomic<bool> active{true};
    std::thread worker;
    AutoMouse(int f,ino_t i):fd(f),inode(i){}
};

void auto_mouse_reader(MouseState& st) {
    std::map<std::string,std::unique_ptr<AutoMouse>> mice;
    // Button ownership is independent for each mouse; only key events touch
    // this map. Discovery and filesystem access never run in a data reader.
    std::map<std::string,uint16_t> buttons;
    auto publish_buttons_locked=[&]() {
        uint16_t merged=0;
        for (auto& b:buttons) merged|=b.second;
        st.buttons=merged;
    };
    auto remove=[&](std::string path) {
        auto found=mice.find(path);
        if(found==mice.end())return;
        found->second->active=false;
        if(found->second->worker.joinable())found->second->worker.join();
        mice.erase(found);
        std::cout<<"[MOUSE] detached "<<path<<std::endl;
    };
    auto scan=[&]() {
        std::vector<std::string> removed;
        for(auto& m:mice){
            struct stat s{};
            if(!m.second->active||stat(m.first.c_str(),&s)!=0||s.st_ino!=m.second->inode)
                removed.push_back(m.first);
        }
        for(auto& path:removed)remove(path);
        std::error_code ec;
        for(auto& entry:std::filesystem::directory_iterator("/dev/input",ec)){
            const auto name=entry.path().filename().string();
            if(name.rfind("event",0)!=0||name.size()==5||
               !std::all_of(name.begin()+5,name.end(),[](unsigned char c){return std::isdigit(c);}))continue;
            std::string path=entry.path().string();
            if(mice.count(path))continue;
            int fd=open(path.c_str(),O_RDONLY|O_NONBLOCK|O_CLOEXEC);
            if(fd<0)continue;
            struct stat s{};
            if(!relative_mouse(fd)||fstat(fd,&s)!=0||ioctl(fd,EVIOCGRAB,1)<0){close(fd);continue;}
            // Preserve the established single-event, blocking-read path.
            fcntl(fd,F_SETFL,fcntl(fd,F_GETFL)&~O_NONBLOCK);
            auto mouse=std::make_unique<AutoMouse>(fd,s.st_ino);
            AutoMouse* self=mouse.get();
            {std::lock_guard<std::mutex> lock(st.mtx);
             buttons[path]=mouse_buttons(fd);publish_buttons_locked();}
            self->worker=std::thread([&,path,self]{
                pollfd pfd{};pfd.fd=self->fd;pfd.events=POLLIN;
                bool dropped=false;int errors=0;
                while(global_running&&self->active){
                    int pr=poll(&pfd,1,100);
                    if(pr<0){if(errno==EINTR)continue;break;}
                    if(pr==0)continue;
                    if(!(pfd.revents&POLLIN))break;
                    input_event ev{};
                    ssize_t n=read(self->fd,&ev,sizeof(ev));
                    if(n!=sizeof(ev)){
                        if(n==0)break;
                        if(errno==EINTR||errno==EAGAIN)continue;
                        if(++errors>10)break;
                        usleep(1000);continue;
                    }
                    errors=0;
                    if(ev.type==EV_SYN&&ev.code==SYN_DROPPED){dropped=true;continue;}
                    if(dropped){
                        if(ev.type==EV_SYN&&ev.code==SYN_REPORT){
                            auto current=mouse_buttons(self->fd);
                            std::lock_guard<std::mutex> lock(st.mtx);
                            buttons[path]=current;publish_buttons_locked();dropped=false;
                        }
                        continue;
                    }
                    std::lock_guard<std::mutex> lock(st.mtx);
                    if(ev.type==EV_REL){
                        if(ev.code==REL_X)st.rel_x+=ev.value;
                        else if(ev.code==REL_Y)st.rel_y+=ev.value;
                        else if(ev.code==REL_WHEEL)st.rel_wheel+=ev.value;
                        else if(ev.code==REL_HWHEEL)st.rel_hwheel+=ev.value;
                    }else if(ev.type==EV_KEY&&ev.code>=BTN_LEFT&&ev.code<=BTN_TASK){
                        uint16_t bit=1<<(ev.code-BTN_LEFT);
                        if(ev.value)buttons[path]|=bit;else buttons[path]&=~bit;
                        publish_buttons_locked();
                    }
                }
                ioctl(self->fd,EVIOCGRAB,0);close(self->fd);
                {std::lock_guard<std::mutex> lock(st.mtx);buttons.erase(path);publish_buttons_locked();}
                self->active=false;
            });
            mice.emplace(path,std::move(mouse));
            char label[256]={};ioctl(fd,EVIOCGNAME(sizeof(label)),label);
            std::cout<<"[MOUSE] attached "<<path<<" "<<label<<std::endl;
        }
    };
    // A 500ms discovery target runs only in this supervisor. Input threads
    // wake immediately for their own mouse and never wait for a directory scan.
    std::cout<<"[MOUSE] automatic input: dedicated reader per mouse, hotplug enabled"<<std::endl;
    while(global_running){scan();std::this_thread::sleep_for(std::chrono::milliseconds(500));}
    while(!mice.empty())remove(mice.begin()->first);
}
} // namespace

void reader_thread(const std::string& dev, MouseState& st) {
    if (dev.empty()) {auto_mouse_reader(st);return;}
    int fd=open(dev.c_str(),O_RDONLY);
    if (fd<0) { std::cerr<<"无法打开鼠标\n"; global_running=false; return; }
    if (ioctl(fd,EVIOCGRAB,1)<0) std::cerr<<"警告: 无法独占鼠标\n";
    else std::cout<<"✅ 已独占: "<<dev<<"\n";
    struct pollfd pfd{}; pfd.fd=fd; pfd.events=POLLIN;
    struct input_event ev; int errs=0;
    while (global_running) {
        int pr=poll(&pfd,1,100);
        if (pr<0) { if(errno==EINTR)continue; global_running=false; break; }
        if (pr==0) continue;
        if (!(pfd.revents&POLLIN)) { std::cerr<<"鼠标断开\n"; global_running=false; break; }
        ssize_t n=read(fd,&ev,sizeof(ev));
        if (n==(ssize_t)sizeof(ev)) { errs=0;
            std::lock_guard<std::mutex> lk(st.mtx);
            if (ev.type==EV_REL) {
                if(ev.code==REL_X)st.rel_x+=ev.value;
                else if(ev.code==REL_Y)st.rel_y+=ev.value;
                else if(ev.code==REL_WHEEL)st.rel_wheel+=ev.value;
                else if(ev.code==REL_HWHEEL)st.rel_hwheel+=ev.value;
            } else if (ev.type==EV_KEY&&ev.code>=BTN_LEFT&&ev.code<=BTN_TASK) {
                int idx=ev.code-BTN_LEFT;
                if(ev.value)st.buttons|=(1<<idx); else st.buttons&=~(1<<idx); }
        } else if (n<0&&errno!=EINTR&&errno!=EAGAIN) {
            if(++errs>10){std::cerr<<"鼠标读取失败\n";global_running=false;break;} usleep(1000); }
    }
    close(fd);
}

// ========================= USB 鼠标身份 =========================
// 设备身份 = Linux Foundation 通用 gadget 身份 (验收主机 Windows 侧已按此身份
//   绑定 HID 类驱动, 身份不变), 引导协议接口 (subclass=1/protocol=2) 与 100mA
//   上限 (bMaxPower=50 单位 2mA; VBUS 请求由该字节导出, 见 io/usbraw) 同为主机
//   侧的既有事实。aarch64 小端, 描述符 __le16 字段直写数值。

// 报告描述符 — 报文格式的唯一事实源 (HID 类描述符的 wDescriptorLength 由本数组
//   长度编译期导出): Report ID 0x02 + 16 键 (报文字节 1–2) + X/Y s16 相对位移
//   (3–6) + 滚轮 s8 (7) + AC Pan s8 (8), 与 9 字节报文逐字段对应。
static constexpr uint8_t MOUSE_REPORT_DESC[] = {
    0x05, 0x01,       // Usage Page (Generic Desktop)
    0x09, 0x02,       // Usage (Mouse)
    0xA1, 0x01,       // Collection (Application)
    0x85, 0x02,       //   Report ID (2)
    0x09, 0x01,       //   Usage (Pointer)
    0xA1, 0x00,       //   Collection (Physical)
    0x05, 0x09,       //     Usage Page (Button)
    0x19, 0x01,       //     Usage Minimum (Button 1)
    0x29, 0x10,       //     Usage Maximum (Button 16)
    0x15, 0x00,       //     Logical Minimum (0)
    0x25, 0x01,       //     Logical Maximum (1)
    0x75, 0x01,       //     Report Size (1)
    0x95, 0x10,       //     Report Count (16)
    0x81, 0x02,       //     Input (Data,Var,Abs) — 按钮 u16
    0x05, 0x01,       //     Usage Page (Generic Desktop)
    0x09, 0x30,       //     Usage (X)
    0x09, 0x31,       //     Usage (Y)
    0x16, 0x00, 0x80, //     Logical Minimum (-32768)
    0x26, 0xFF, 0x7F, //     Logical Maximum (32767)
    0x75, 0x10,       //     Report Size (16)
    0x95, 0x02,       //     Report Count (2)
    0x81, 0x06,       //     Input (Data,Var,Rel) — X/Y s16LE
    0x09, 0x38,       //     Usage (Wheel)
    0x15, 0x81,       //     Logical Minimum (-127)
    0x25, 0x7F,       //     Logical Maximum (127)
    0x75, 0x08,       //     Report Size (8)
    0x95, 0x01,       //     Report Count (1)
    0x81, 0x06,       //     Input (Data,Var,Rel) — 滚轮 s8
    0x05, 0x0C,       //     Usage Page (Consumer)
    0x0A, 0x38, 0x02, //     Usage (AC Pan)
    0x15, 0x81,       //     Logical Minimum (-127)
    0x25, 0x7F,       //     Logical Maximum (127)
    0x75, 0x08,       //     Report Size (8)
    0x95, 0x01,       //     Report Count (1)
    0x81, 0x06,       //     Input (Data,Var,Rel) — 水平滚轮 s8
    0xC0,             //   End Collection (Physical)
    0xC0,             // End Collection (Application)
};
constexpr uint16_t REPORT_DESC_LEN = sizeof(MOUSE_REPORT_DESC);

// 配置节 34B = config 9 + interface 9 + HID 类描述符 9 + endpoint 7; 端点
//   bInterval=1: 高速下单位 125µs 微帧 (USB 2.0 §9.6.6) → 主机取走一次报告的
//   能力 8kHz, 远高于 1kHz 拍率 —— 于是实际报告率由拍率决定 (见 usbraw.h 的
//   槽位模型), bInterval 无需随拍率改动。
static constexpr uint8_t MOUSE_CONFIG[34] = {
    0x09, USB_DT_CONFIG, (uint8_t)sizeof(MOUSE_CONFIG), 0x00,   // wTotalLength = 全长
    0x01,             //   bNumInterfaces = 1
    0x01,             //   bConfigurationValue = 1
    0x00,             //   iConfiguration (无配置串)
    0x80,             //   bmAttributes: 总线供电, 无远程唤醒
    0x32,             //   bMaxPower = 50 (单位 2mA) = 100mA (VBUS 请求由本字节导出)
    0x09, USB_DT_INTERFACE,
    0x00,             //   bInterfaceNumber = 0
    0x00,             //   bAlternateSetting = 0
    0x01,             //   bNumEndpoints = 1
    0x03,             //   bInterfaceClass = HID
    0x01,             //   bInterfaceSubClass = 1 (boot)
    0x02,             //   bInterfaceProtocol = 2 (mouse)
    0x00,             //   iInterface (无接口串)
    0x09, HID_DT_HID,
    0x11, 0x01,       //   bcdHID = 1.11 (HID 规范版本)
    0x00,             //   bCountryCode = 无本地化
    0x01,             //   bNumDescriptors = 1
    HID_DT_REPORT,    //   类描述符: 报告描述符
    (uint8_t)(REPORT_DESC_LEN & 0xFF),                        //   wDescriptorLength
    (uint8_t)(REPORT_DESC_LEN >> 8),                          //     = 报告描述符数组长度 (编译期导出)
    0x07, USB_DT_ENDPOINT,
    0x81,             //   bEndpointAddress = IN1
    0x03,             //   bmAttributes = interrupt
    (uint8_t)HID_REPORT_LEN, 0x00,                            //   wMaxPacketSize = 报文长度
    0x01,             //   bInterval = 1 (见上)
};
static_assert(MOUSE_CONFIG[2] == sizeof(MOUSE_CONFIG) && MOUSE_CONFIG[3] == 0,
              "配置节 wTotalLength 必须等于数组全长");

// 无序列号: 常见有线鼠标不提供, 且固定编号会让每台部署设备在主机侧互相可关联.
// iSerialNumber=0 时主机不下发该串请求, 表中也就不存在这一项.
static const UsbRawStringDef MOUSE_STRINGS[] = {
    { 1, "Generic" }, { 2, "USB Mouse" },
};

// 设备限定符: 高速设备必答 (USB 2.0 §9.6.2) — bMaxPacketSize0 与设备描述符一致
static const usb_qualifier_descriptor MOUSE_QUALIFIER = {
    (uint8_t)sizeof(usb_qualifier_descriptor), USB_DT_DEVICE_QUALIFIER,
    0x0200, 0, 0, 0, 64, 1, 0,
};

static UsbRawDeviceDef build_mouse_usb() {
    UsbRawDeviceDef d{};
    usb_device_descriptor& dev = d.device;
    dev.bLength          = USB_DT_DEVICE_SIZE;
    dev.bDescriptorType  = USB_DT_DEVICE;
    dev.bcdUSB           = 0x0200;             // USB 2.0
    dev.bDeviceClass     = 0;                  // 类在接口级定义 (HID 设备惯例)
    dev.bDeviceSubClass  = 0;
    dev.bDeviceProtocol  = 0;
    dev.bMaxPacketSize0  = 64;                // = USBRAW_PKT_MAX (ep0 应答单包即完整)
    dev.idVendor         = 0x1d6b;            // Linux Foundation
    dev.idProduct        = 0x0104;            // 通用 gadget 身份 (见上)
    dev.bcdDevice        = 0x0300;
    dev.iManufacturer    = 1;
    dev.iProduct         = 2;
    dev.iSerialNumber    = 0;                 // 见字符串表注 (不提供序列号)
    dev.bNumConfigurations = 1;

    d.qualifier          = &MOUSE_QUALIFIER;

    usb_endpoint_descriptor& ep = d.ep_in;
    ep.bLength           = USB_DT_ENDPOINT_SIZE;
    ep.bDescriptorType   = USB_DT_ENDPOINT;
    ep.bEndpointAddress  = 0x81;              // IN1
    ep.bmAttributes      = USB_ENDPOINT_XFER_INT;
    ep.wMaxPacketSize    = (uint16_t)HID_REPORT_LEN;    // 报文长度编译期绑定
    ep.bInterval         = 1;                 // 见配置节 bInterval 注

    d.config            = MOUSE_CONFIG;
    d.config_len        = sizeof(MOUSE_CONFIG);
    d.report_desc       = MOUSE_REPORT_DESC;
    d.report_desc_len   = REPORT_DESC_LEN;
    d.speed             = USB_SPEED_HIGH;     // 端点 bInterval=1 按高速微帧解释 (见配置节注)
    d.strings           = MOUSE_STRINGS;
    d.string_count      = (uint8_t)(sizeof(MOUSE_STRINGS) / sizeof(MOUSE_STRINGS[0]));
    d.vendor_request    = nullptr;            // 鼠标无设备特有请求 → 非标准请求段 STALL (类段走内建 HID 表)
    d.has_ep_out        = false;              // 鼠标协议是单端点的 (主机不向鼠标写数据)
    d.rate_trace        = true;               // 提交率/写完成率是本后端的实测项 (见 usbraw 发送线程)
    d.rate_tag          = "USB-HID";
    return d;
}

void hid_report_submit(UsbRawSession& usb, int16_t rx, int16_t ry, int8_t w, int8_t hw, uint16_t btns,
                       const std::function<void(std::array<uint8_t,HID_REPORT_LEN>&,int16_t,int16_t)>& overlay) {
    std::array<uint8_t,HID_REPORT_LEN> rpt{};
    rpt[0]=0x02; rpt[1]=btns&0xFF; rpt[2]=btns>>8;
    rpt[3]=rx&0xFF; rpt[4]=rx>>8; rpt[5]=ry&0xFF; rpt[6]=ry>>8;
    rpt[7]=w; rpt[8]=hw;
    if (overlay) overlay(rpt,rx,ry);
    usbraw_submit(usb, rpt.data(), HID_REPORT_LEN);
}

static std::thread g_reader;

bool hid_mouse_start(MouseState& st, UsbRawSession& usb, const std::string& keyword) {
    std::string real_dev=keyword.empty()?"":find_mouse_device(keyword);
    if (!keyword.empty()&&real_dev.empty()) return false;
    std::cout<<"✅ 鼠标: "<<real_dev<<"\n";
    g_reader = std::thread(reader_thread, real_dev, std::ref(st));
    static const UsbRawDeviceDef usb_dev = build_mouse_usb();   // 会话持有指针: 进程级寿命
    if (!usbraw_start(usb, usb_dev)) {
        global_running = false;               // 让读取线程退出 (poll 100ms 粒度)
        if (g_reader.joinable()) g_reader.join();
        return false;
    }
    return true;
}

void hid_mouse_stop(UsbRawSession& usb) {
    // 读取线程的退出条件是 global_running — stop 停掉自己起的一切, 不依赖调用方
    //   在何时置位 (停机路径本身只走一次, 幂等)
    global_running = false;
    usbraw_stop(usb);                         // close 即解绑 UDC
    if (g_reader.joinable()) g_reader.join(); // 读取线程经 global_running 退出
}

static int g_gadget_fd=-1;
static TaggedHidAxis g_pending_x,g_pending_y;
static int g_pending_wheel=0;
static unsigned long g_gadget_reports=0,g_gadget_busy=0;
static HidButtonState g_gadget_buttons;
static uint8_t g_gadget_button_mask=0;

bool hid_gadget_start(MouseState& st, const std::string& keyword, const std::string& device) {
    // Buttons and padding occupy one byte; X, Y and wheel are signed bytes.
    const auto mouse_descriptor=[](uint8_t buttons) {
        return std::vector<uint8_t>{
            0x05,0x01,0x09,0x02,0xa1,0x01,0x09,0x01,0xa1,0x00,0x05,0x09,0x19,0x01,0x29,buttons,
            0x15,0x00,0x25,0x01,0x95,buttons,0x75,0x01,0x81,0x02,0x95,0x01,0x75,uint8_t(8-buttons),0x81,0x03,
            0x05,0x01,0x09,0x30,0x09,0x31,0x09,0x38,0x15,0x81,0x25,0x7f,0x75,0x08,0x95,0x03,
            0x81,0x06,0xc0,0xc0};
    };
    const auto three_button=mouse_descriptor(3),five_button=mouse_descriptor(5);
    std::string dev=keyword.empty()?"":find_mouse_device(keyword);
    if (!keyword.empty()&&dev.empty()) return false;
    int button_count=0;
    const std::filesystem::path gadget_root="/sys/kernel/config/usb_gadget";
    for (auto& gadget:std::filesystem::directory_iterator(gadget_root)) {
        auto functions=gadget.path()/"functions";
        if (!std::filesystem::exists(functions)) continue;
        for (auto& f:std::filesystem::directory_iterator(functions)) {
            if (f.path().filename().string().rfind("hid.",0)!=0) continue;
            std::ifstream d(f.path()/"dev"); std::string node; d>>node;
            struct stat stbuf{};
            if (stat(device.c_str(),&stbuf)!=0 || !S_ISCHR(stbuf.st_mode)) continue;
            // configfs exposes the hidg minor index through major:minor.
            if (node!=std::to_string(major(stbuf.st_rdev))+":"+std::to_string(minor(stbuf.st_rdev))) continue;
            std::ifstream desc(f.path()/"report_desc",std::ios::binary);
            std::vector<uint8_t> bytes((std::istreambuf_iterator<char>(desc)),{});
            int length=0; std::ifstream(f.path()/"report_length")>>length;
            if(length==4)
                button_count=bytes==five_button?5:bytes==three_button?3:0;
        }
    }
    if (!button_count) { std::cerr<<"HID gadget descriptor does not match the 4-byte encoder\n"; return false; }
    g_gadget_button_mask=uint8_t((1u<<button_count)-1);
    g_gadget_fd=open(device.c_str(),O_WRONLY|O_NONBLOCK);
    if (g_gadget_fd<0) { std::cerr<<"Cannot open HID gadget: "<<device<<"\n"; return false; }
    g_pending_x={};g_pending_y={};g_pending_wheel=0;
    g_gadget_reports=g_gadget_busy=0;
    g_gadget_buttons=HidButtonState{};
    g_auto_fire_requested=g_auto_fire_accepted=g_auto_fire_busy=false;
    g_reader=std::thread(reader_thread,dev,std::ref(st));
    std::cout<<"[HIDG] "<<device<<"; "<<button_count<<" mouse buttons; composite USB network retained\n";
    return true;
}

bool hid_gadget_has_side_buttons(){return (g_gadget_button_mask&BOTH_SIDE_KEYS)==BOTH_SIDE_KEYS;}

std::pair<int,int> hid_gadget_submit(const std::array<uint8_t,HID_REPORT_LEN>& report,int recoil_x,int recoil_y,bool recoil_active) {
    std::pair<int,int> accepted_recoil{};
    g_gadget_buttons.request(uint8_t(report[1]&g_gadget_button_mask),g_auto_fire_requested.load());
    // Preserve relative motion across normal endpoint back-pressure. The bound
    // is the internal signed-16 report domain, rather than an unbounded queue.
    if(!recoil_active){g_pending_x.cancel_recoil();g_pending_y.cancel_recoil();}
    g_pending_x.add((int16_t)(report[3]|(report[4]<<8)),recoil_x);
    g_pending_y.add((int16_t)(report[5]|(report[6]<<8)),recoil_y);
    g_pending_wheel=std::clamp(g_pending_wheel+(int8_t)report[7],-32767,32767);
    do {
        // Signed-8 relative fields have the descriptor's [-127,127] domain.
        const auto x=g_pending_x.peek(),y=g_pending_y.peek();
        int sx=x.total(),sy=y.total();
        int sw=std::clamp(g_pending_wheel,-127,127);
        uint8_t out[4]={g_gadget_buttons.desired(),uint8_t(sx),uint8_t(sy),uint8_t(sw)};
        ssize_t n=write(g_gadget_fd,out,sizeof(out));
        if (n!=sizeof(out)) {
            g_gadget_buttons.written(false);g_auto_fire_busy=true;
            if (n<0&&(errno==EAGAIN||errno==EWOULDBLOCK)) { ++g_gadget_busy; return accepted_recoil; }
            std::cerr<<"HID gadget write failed\n"; global_running=false; return accepted_recoil;
        }
        g_gadget_buttons.written(true);g_auto_fire_busy=false;
        g_auto_fire_accepted=g_gadget_buttons.automatic_accepted();
        // Accepted camera motion excludes feedforward paired with weapon recoil.
        g_counts.add(std::chrono::steady_clock::now(),x.normal,y.normal);
        accepted_recoil.first+=x.recoil;accepted_recoil.second+=y.recoil;
        ++g_gadget_reports;
        g_pending_x.commit(x);g_pending_y.commit(y);g_pending_wheel-=sw;
    } while (g_pending_x.pending()||g_pending_y.pending()||g_pending_wheel);
    return accepted_recoil;
}

void hid_gadget_stop() {
    g_auto_fire_requested=false;
    global_running=false;
    if (g_reader.joinable()) g_reader.join();
    if (g_gadget_fd>=0) {
        const uint8_t neutral[4]={};
        (void)write(g_gadget_fd,neutral,sizeof(neutral));
        close(g_gadget_fd); g_gadget_fd=-1;
    }
    auto accepted=g_counts.cum();
    std::cout<<"[HIDG_SUMMARY] reports="<<g_gadget_reports<<" busy="<<g_gadget_busy
             <<" accepted_x="<<accepted.first<<" accepted_y="<<accepted.second
             <<" pending_x="<<g_pending_x.normal+g_pending_x.recoil
             <<" pending_y="<<g_pending_y.normal+g_pending_y.recoil<<"\n";
}
