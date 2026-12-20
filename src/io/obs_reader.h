#pragma once

#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <cstring>
#include <iostream>
#include <mutex>
#include <string>
#include <thread>

#include <arpa/inet.h>
#include <netinet/in.h>
#include <poll.h>
#include <sys/socket.h>
#include <unistd.h>

#include <opencv2/videoio.hpp>

// Non-blocking UDP MPEG-TS H.264/H.265 receiver for OBS center-crop streaming
// over the private USB link (192.168.55.1). Waits with a lightweight POSIX UDP
// probe while OBS is idle so mouse passthrough never stalls, then attaches
// hardware NVDEC (zero-copy NV12) and publishes only the newest decoded frame.
class ObsUdpReader {
    std::atomic<bool>& running_;
    double max_age_ms_;
    std::atomic<bool> stopping_{false};
    std::atomic<bool> connected_{false};
    std::atomic<uint64_t> received_{0};
    std::atomic<uint64_t> dropped_{0};
    std::atomic<uint64_t> epoch_{0};

    std::string bind_ip_;
    int port_ = 18805;
    int width_ = 416;
    int height_ = 416;
    std::string codec_ = "h264";

    std::thread worker_;
    mutable std::mutex mutex_;
    std::condition_variable ready_;
    cv::Mat latest_;
    uint64_t sequence_ = 0;
    uint64_t consumed_ = 0;
    uint64_t latest_epoch_ = 0;
    std::chrono::steady_clock::time_point latest_at_;

    bool wait_for_udp_packets() {
        const int fd = ::socket(AF_INET, SOCK_DGRAM, 0);
        if (fd < 0) return false;
        int reuse = 1;
        ::setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &reuse, sizeof(reuse));
        sockaddr_in addr{};
        addr.sin_family = AF_INET;
        addr.sin_port = htons(uint16_t(port_));
        if (::inet_pton(AF_INET, bind_ip_.c_str(), &addr.sin_addr) != 1) {
            ::close(fd);
            return false;
        }
        if (::bind(fd, reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) < 0) {
            ::close(fd);
            std::this_thread::sleep_for(std::chrono::milliseconds(200));
            return false;
        }
        while (running_.load() && !stopping_.load()) {
            pollfd pfd{fd, POLLIN, 0};
            const int rc = ::poll(&pfd, 1, 200);
            if (rc > 0 && (pfd.revents & POLLIN)) {
                uint8_t probe[188];
                const ssize_t n = ::recv(fd, probe, sizeof(probe), MSG_DONTWAIT);
                if (n > 0) {
                    ::close(fd);
                    return true;
                }
            }
        }
        ::close(fd);
        return false;
    }

    std::string build_nvdec_pipeline() const {
        const std::string parser = (codec_ == "h265") ? "h265parse" : "h264parse";
        return "udpsrc address=" + bind_ip_ + " port=" + std::to_string(port_) +
               " buffer-size=524288 caps=\"video/mpegts,systemstream=true,packetsize=188\""
               " ! tsdemux latency=0 ! queue max-size-buffers=1 leaky=downstream"
               " ! " + parser +
               " ! nvv4l2decoder disable-dpb=true enable-max-performance=1 num-extra-surfaces=0"
               " ! nvvidconv output-buffers=1 ! video/x-raw,format=NV12,width=" +
               std::to_string(width_) + ",height=" + std::to_string(height_) +
               " ! appsink drop=true max-buffers=1 sync=false";
    }

    std::string build_sw_pipeline() const {
        const std::string parser = (codec_ == "h265") ? "h265parse" : "h264parse";
        const std::string dec = (codec_ == "h265") ? "avdec_h265" : "avdec_h264";
        return "udpsrc address=" + bind_ip_ + " port=" + std::to_string(port_) +
               " buffer-size=524288 caps=\"video/mpegts,systemstream=true,packetsize=188\""
               " ! tsdemux latency=0 ! queue max-size-buffers=1 leaky=downstream"
               " ! " + parser + " ! " + dec +
               " ! videoscale ! videoconvert ! video/x-raw,format=BGR,width=" +
               std::to_string(width_) + ",height=" + std::to_string(height_) +
               " ! appsink drop=true max-buffers=1 sync=false";
    }

    void run_loop() {
        const std::string hw_pipe = build_nvdec_pipeline();
        const std::string sw_pipe = build_sw_pipeline();
        while (running_.load() && !stopping_.load()) {
            connected_.store(false);
            if (!wait_for_udp_packets()) continue;
            if (!running_.load() || stopping_.load()) break;

            cv::VideoCapture cap;
            bool opened = cap.open(hw_pipe, cv::CAP_GSTREAMER,
                {cv::CAP_PROP_OPEN_TIMEOUT_MSEC, 3000, cv::CAP_PROP_READ_TIMEOUT_MSEC, 1000});
            const char* backend = "NVDEC NV12";
            if (!opened && running_.load() && !stopping_.load()) {
                opened = cap.open(sw_pipe, cv::CAP_GSTREAMER,
                    {cv::CAP_PROP_OPEN_TIMEOUT_MSEC, 3000, cv::CAP_PROP_READ_TIMEOUT_MSEC, 1000});
                backend = "SW BGR";
            }
            if (!opened) {
                std::this_thread::sleep_for(std::chrono::milliseconds(200));
                continue;
            }
            const uint64_t cur_epoch = epoch_.fetch_add(1) + 1;
            std::cout << "[OBS INPUT] stream attached (" << backend << ", "
                      << width_ << "x" << height_ << ", " << codec_
                      << ", udp://" << bind_ip_ << ":" << port_ << ")\n";
            int consecutive_misses = 0;
            while (running_.load() && !stopping_.load()) {
                cv::Mat frame;
                if (!cap.read(frame) || frame.empty()) {
                    if (++consecutive_misses >= 2) break;
                    continue;
                }
                consecutive_misses = 0;
                connected_.store(true);
                received_.fetch_add(1);
                const auto stamp = std::chrono::steady_clock::now();
                {
                    std::lock_guard<std::mutex> lock(mutex_);
                    if (sequence_ > consumed_) dropped_.fetch_add(1);
                    latest_ = std::move(frame);
                    ++sequence_;
                    latest_epoch_ = cur_epoch;
                    latest_at_ = stamp;
                }
                ready_.notify_one();
            }
            cap.release();
            if (connected_.exchange(false)) {
                std::cout << "[OBS INPUT] stream stopped; waiting for next OBS stream\n";
            }
        }
        connected_.store(false);
        ready_.notify_all();
    }

public:
    ObsUdpReader(std::atomic<bool>& running, double max_age_ms)
        : running_(running), max_age_ms_(max_age_ms) {}
    ~ObsUdpReader() { close(); }

    bool open(const std::string& bind_ip, int port, int width, int height, const std::string& codec) {
        if (port < 1024 || port > 65535 || width <= 0 || height <= 0) return false;
        if (codec != "h264" && codec != "h265") return false;
        bind_ip_ = bind_ip;
        port_ = port;
        width_ = width;
        height_ = height;
        codec_ = codec;
        stopping_.store(false);
        worker_ = std::thread([this] { run_loop(); });
        return true;
    }

    bool read(cv::Mat& image, uint64_t& out_epoch) {
        std::unique_lock<std::mutex> lock(mutex_);
        ready_.wait_for(lock, std::chrono::milliseconds(50),
                        [this] { return sequence_ > consumed_ || stopping_.load() || !running_.load(); });
        if (sequence_ <= consumed_ || stopping_.load() || !running_.load()) return false;
        consumed_ = sequence_;
        const double age_ms = std::chrono::duration<double, std::milli>(
            std::chrono::steady_clock::now() - latest_at_).count();
        if (age_ms > max_age_ms_) return false;
        image = latest_;
        out_epoch = latest_epoch_;
        return true;
    }

    bool connected() const { return connected_.load(); }
    uint64_t received() const { return received_.load(); }
    uint64_t dropped() const { return dropped_.load(); }

    void close() {
        stopping_.store(true);
        ready_.notify_all();
        if (worker_.joinable()) worker_.join();
        connected_.store(false);
    }
};
