// Kernel uinput regression for the input reader. No USB output is opened.
#include "io/hid_mouse.h"
#include <linux/uinput.h>
#include <fcntl.h>
#include <sys/ioctl.h>
#include <unistd.h>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <cstring>
#include <stdexcept>
#include <thread>

struct Mouse {
    int fd=-1;
    std::string name;
    explicit Mouse(const char* label):name(std::string("Nano hotplug test ")+label+std::to_string(getpid())) {
        fd=open("/dev/uinput",O_WRONLY|O_NONBLOCK);
        if(fd<0) throw std::runtime_error("/dev/uinput unavailable");
        ioctl(fd,UI_SET_EVBIT,EV_KEY);ioctl(fd,UI_SET_KEYBIT,BTN_LEFT);ioctl(fd,UI_SET_KEYBIT,BTN_RIGHT);
        ioctl(fd,UI_SET_EVBIT,EV_REL);ioctl(fd,UI_SET_RELBIT,REL_X);ioctl(fd,UI_SET_RELBIT,REL_Y);
        uinput_setup setup{};setup.id.bustype=BUS_USB;setup.id.vendor=0x1234;setup.id.product=0x5678;
        std::strncpy(setup.name,name.c_str(),UINPUT_MAX_NAME_SIZE-1);
        if(ioctl(fd,UI_DEV_SETUP,&setup)<0||ioctl(fd,UI_DEV_CREATE)<0) throw std::runtime_error("uinput create failed");
    }
    void unplug(){if(fd>=0){ioctl(fd,UI_DEV_DESTROY);close(fd);fd=-1;}}
    ~Mouse(){unplug();}
    void event(int type,int code,int value){input_event ev{};ev.type=type;ev.code=code;ev.value=value;
        if(write(fd,&ev,sizeof(ev))!=sizeof(ev)) throw std::runtime_error("uinput write failed");}
    void sync(){event(EV_SYN,SYN_REPORT,0);}
};

template<class F> void require_eventually(F condition,const char* message) {
    auto until=std::chrono::steady_clock::now()+std::chrono::seconds(3);
    do {if(condition()){std::cout<<"PASS "<<message<<std::endl;return;}
        std::this_thread::sleep_for(std::chrono::milliseconds(20));
    } while(std::chrono::steady_clock::now()<until);
    throw std::runtime_error(message);
}

bool grabbed(const std::string& name){
    for(auto& entry:std::filesystem::directory_iterator("/sys/class/input")){
        std::string node=entry.path().filename().string();if(node.rfind("event",0)!=0)continue;
        std::ifstream file(entry.path()/"device/name");std::string value;std::getline(file,value);
        if(value!=name)continue;
        int fd=open(("/dev/input/"+node).c_str(),O_RDONLY|O_NONBLOCK);if(fd<0)continue;
        int result=ioctl(fd,EVIOCGRAB,1);bool busy=result<0&&errno==EBUSY;
        if(result==0)ioctl(fd,EVIOCGRAB,0);close(fd);return busy;
    }return false;
}

int main(){
    MouseState st;global_running=true;
    std::thread reader(reader_thread,"",std::ref(st));
    int result=0;
    try{
        Mouse a("A"),b("B");
        require_eventually([&]{return grabbed(a.name)&&grabbed(b.name);},"two mice attached");
        a.event(EV_REL,REL_X,17);a.event(EV_REL,REL_Y,-5);a.event(EV_KEY,BTN_LEFT,1);a.sync();
        b.event(EV_REL,REL_X,23);b.event(EV_REL,REL_Y,8);b.event(EV_KEY,BTN_RIGHT,1);b.sync();
        require_eventually([&]{std::lock_guard<std::mutex> lock(st.mtx);return st.rel_x==40&&st.rel_y==3&&st.buttons==3;},"movement and independent buttons merged");
        a.event(EV_KEY,BTN_LEFT,0);a.sync();
        require_eventually([&]{std::lock_guard<std::mutex> lock(st.mtx);return st.buttons==2;},"one release preserves the other mouse button");
        b.unplug();
        require_eventually([&]{std::lock_guard<std::mutex> lock(st.mtx);return st.buttons==0;},"unplug clears held button");
        a.event(EV_REL,REL_X,11);a.sync();
        require_eventually([&]{std::lock_guard<std::mutex> lock(st.mtx);return st.rel_x==51;},"remaining mouse stays active");
        a.unplug();std::this_thread::sleep_for(std::chrono::milliseconds(150));
        if(!global_running)throw std::runtime_error("reader stopped after unplug");
        Mouse c("C");require_eventually([&]{return grabbed(c.name);},"replacement mouse discovered without restart");
        c.event(EV_REL,REL_X,13);c.sync();
        require_eventually([&]{std::lock_guard<std::mutex> lock(st.mtx);return st.rel_x==64;},"replacement movement delivered");
    }catch(const std::exception& e){std::cerr<<"FAIL "<<e.what()<<std::endl;result=1;}
    global_running=false;reader.join();
    std::cout<<(result?"FAILED":"ALL HOTPLUG TESTS PASS")<<std::endl;return result;
}
