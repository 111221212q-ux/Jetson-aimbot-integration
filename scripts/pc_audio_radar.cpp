#include <winsock2.h>
#include <windows.h>
#include <audioclient.h>
#include <tlhelp32.h>

#include <algorithm>
#include <atomic>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cwchar>
#include <memory>
#include <string_view>

// Windows SDK COM interface layouts, also usable with older MinGW headers.
struct IActivateAudioInterfaceAsyncOperation : IUnknown {
    virtual HRESULT STDMETHODCALLTYPE GetActivateResult(HRESULT*, IUnknown**) = 0;
};
struct IActivateAudioInterfaceCompletionHandler : IUnknown {
    virtual HRESULT STDMETHODCALLTYPE ActivateCompleted(IActivateAudioInterfaceAsyncOperation*) = 0;
};

namespace {
constexpr char nanoAddress[] = "192.168.55.1";
constexpr unsigned short radarPort = 18805;
constexpr DWORD reportPeriodMs = 40;   // 25 visual updates per second
constexpr DWORD processScanMs = 1000;  // Check for game start and exit once per second
constexpr DWORD activationTimeoutMs = 5000;
constexpr double levelFloorDb = -90;   // Floor slightly above one step of 16-bit PCM
constexpr double pcmScale = 32768;
constexpr DWORD autoConvertPcm = 0x80000000;  // AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM

template<class T> struct ReleaseCom {
    void operator()(T* ptr) const { ptr->Release(); }
};
template<class T> using ComPtr = std::unique_ptr<T, ReleaseCom<T>>;

struct Handle {
    HANDLE value;
    ~Handle() { if (value && value != INVALID_HANDLE_VALUE) CloseHandle(value); }
};

// Windows SDK process-loopback ABI, also usable with older MinGW headers.
struct ActivationParams {
    DWORD type = 1;  // AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK
    DWORD pid;
    DWORD mode = 0;  // PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE
};
using ActivationOperation = IActivateAudioInterfaceAsyncOperation;
using ActivationCallback = IActivateAudioInterfaceCompletionHandler;
constexpr GUID callbackId = {
    0x41d949ab, 0x9862, 0x444a, {0x80, 0xf6, 0xc2, 0x61, 0x33, 0x4d, 0xa5, 0xeb}
};
using ActivateAudio = HRESULT (WINAPI*)(LPCWSTR, REFIID, PROPVARIANT*,
                                        ActivationCallback*, ActivationOperation**);

class Completion final : public ActivationCallback, public IAgileObject {
    std::atomic<ULONG> refs{1};
    ActivationParams params;
public:
    PROPVARIANT variant{};
    Handle ready{CreateEventW(nullptr, FALSE, FALSE, nullptr)};
    HRESULT result = E_UNEXPECTED;
    ComPtr<IAudioClient> client;

    explicit Completion(DWORD pid) : params{1, pid, 0} {
        variant.vt = VT_BLOB;
        variant.blob.cbSize = sizeof(params);
        variant.blob.pBlobData = reinterpret_cast<BYTE*>(&params);
    }

    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID id, void** out) override {
        *out = nullptr;
        if (id != __uuidof(IUnknown) && id != callbackId && id != __uuidof(IAgileObject)) {
            return E_NOINTERFACE;
        }
        *out = id == __uuidof(IAgileObject) ? static_cast<void*>(static_cast<IAgileObject*>(this))
                                           : static_cast<void*>(static_cast<ActivationCallback*>(this));
        AddRef();
        return S_OK;
    }
    ULONG STDMETHODCALLTYPE AddRef() override { return ++refs; }
    ULONG STDMETHODCALLTYPE Release() override {
        const auto remaining = --refs;
        if (!remaining) delete this;
        return remaining;
    }
    HRESULT STDMETHODCALLTYPE ActivateCompleted(ActivationOperation* op) override {
        IUnknown* raw = nullptr;
        HRESULT activation = E_UNEXPECTED;
        result = op->GetActivateResult(&activation, &raw);
        ComPtr<IUnknown> unknown(raw);
        if (SUCCEEDED(result)) result = activation;
        if (SUCCEEDED(result) && !unknown) result = E_UNEXPECTED;
        if (SUCCEEDED(result)) {
            IAudioClient* audio = nullptr;
            result = unknown->QueryInterface(__uuidof(IAudioClient), reinterpret_cast<void**>(&audio));
            client.reset(audio);
        }
        SetEvent(ready.value);
        return S_OK;
    }
};

struct Target {
    DWORD pid = 0;
    const char* game = "idle";
};

Target findTarget(DWORD requestedPid) {
    constexpr struct { const wchar_t* exe; const char* game; } games[] = {
        {L"DeltaForceClient-Win64-Shipping.exe", "delta-force"},
        {L"cs2.exe", "cs2"},
        {L"r5apex.exe", "apex"},
        {L"r5apex_dx12.exe", "apex"},
        {L"VALORANT-Win64-Shipping.exe", "valorant"},
    };
    Handle snapshot{CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)};
    if (snapshot.value == INVALID_HANDLE_VALUE) return {};
    PROCESSENTRY32W entry{};
    entry.dwSize = sizeof(entry);
    if (!Process32FirstW(snapshot.value, &entry)) return {};
    const DWORD foreground = [] {
        DWORD pid = 0;
        GetWindowThreadProcessId(GetForegroundWindow(), &pid);
        return pid;
    }();
    Target first;
    do {
        if (requestedPid) {
            if (entry.th32ProcessID == requestedPid) return {requestedPid, "manual"};
            continue;
        }
        for (const auto& game : games) {
            if (_wcsicmp(entry.szExeFile, game.exe) != 0) continue;
            if (entry.th32ProcessID == foreground) return {foreground, game.game};
            if (!first.pid) first = {entry.th32ProcessID, game.game};
            break;
        }
    } while (Process32NextW(snapshot.value, &entry));
    return first;
}

void publish(SOCKET socket, const sockaddr_in& dest, const char* game,
             double left = levelFloorDb, double right = levelFloorDb) {
    char message[64];
    const int size = std::snprintf(message, sizeof(message), "1 %s %.2f %.2f", game, left, right);
    sendto(socket, message, size, 0, reinterpret_cast<const sockaddr*>(&dest), sizeof(dest));
}

struct Energy {
    double left = 0;
    double right = 0;
    unsigned frames = 0;
    void add(const BYTE* data, UINT32 count, bool silent) {
        frames += count;
        if (silent) return;
        auto samples = reinterpret_cast<const short*>(data);
        for (UINT32 i = 0; i < count; ++i) {
            const double l = *samples++ / pcmScale;
            const double r = *samples++ / pcmScale;
            left += l * l;
            right += r * r;
        }
    }
    double db(double power) const {
        return power > 0 ? std::max(levelFloorDb, 10 * std::log10(power / frames)) : levelFloorDb;
    }
};

HRESULT capture(ActivateAudio activate, const Target& target, DWORD requestedPid,
                SOCKET socket, const sockaddr_in& dest) {
    ComPtr<Completion> callback(new Completion(target.pid));
    if (!callback->ready.value) return HRESULT_FROM_WIN32(GetLastError());
    ActivationOperation* rawOp = nullptr;
    HRESULT hr = activate(L"VAD\\Process_Loopback", __uuidof(IAudioClient), &callback->variant,
                          callback.get(), &rawOp);
    ComPtr<ActivationOperation> operation(rawOp);
    if (FAILED(hr)) return hr;
    if (WaitForSingleObject(callback->ready.value, activationTimeoutMs) != WAIT_OBJECT_0)
        return HRESULT_FROM_WIN32(ERROR_TIMEOUT);
    if (FAILED(callback->result)) return callback->result;
    auto& client = callback->client;

    Handle event{CreateEventW(nullptr, FALSE, FALSE, nullptr)};
    if (!event.value) return HRESULT_FROM_WIN32(GetLastError());
    constexpr WORD channels = 2;
    constexpr DWORD rate = 48000;
    constexpr WORD bits = 16;
    constexpr WORD align = channels * bits / 8;
    WAVEFORMATEX format{WAVE_FORMAT_PCM, channels, rate, rate * align, align, bits, 0};
    hr = client->Initialize(AUDCLNT_SHAREMODE_SHARED,
        AUDCLNT_STREAMFLAGS_LOOPBACK | AUDCLNT_STREAMFLAGS_EVENTCALLBACK |
        autoConvertPcm, 0, 0, &format, nullptr);
    if (FAILED(hr)) return hr;
    hr = client->SetEventHandle(event.value);
    if (FAILED(hr)) return hr;
    IAudioCaptureClient* rawStream = nullptr;
    hr = client->GetService(__uuidof(IAudioCaptureClient), reinterpret_cast<void**>(&rawStream));
    ComPtr<IAudioCaptureClient> stream(rawStream);
    if (FAILED(hr)) return hr;
    hr = client->Start();
    if (FAILED(hr)) return hr;

    auto nextReport = GetTickCount64() + reportPeriodMs;
    auto nextScan = GetTickCount64() + processScanMs;
    Energy energy;
    for (;;) {
        const auto beforeWait = GetTickCount64();
        if (WaitForSingleObject(event.value, beforeWait < nextReport
                ? static_cast<DWORD>(nextReport - beforeWait) : 0) == WAIT_FAILED) {
            hr = HRESULT_FROM_WIN32(GetLastError());
            break;
        }
        UINT32 pending;
        while (SUCCEEDED(hr = stream->GetNextPacketSize(&pending)) && pending) {
            BYTE* data = nullptr;
            UINT32 frames = 0;
            DWORD flags = 0;
            hr = stream->GetBuffer(&data, &frames, &flags, nullptr, nullptr);
            if (FAILED(hr)) break;
            if (hr == AUDCLNT_S_BUFFER_EMPTY) break;
            if (flags & AUDCLNT_BUFFERFLAGS_DATA_DISCONTINUITY) energy = {};
            energy.add(data, frames, !data || (flags & AUDCLNT_BUFFERFLAGS_SILENT));
            hr = stream->ReleaseBuffer(frames);
            if (FAILED(hr)) break;
        }
        if (FAILED(hr)) break;
        const auto now = GetTickCount64();
        if (now >= nextReport) {
            publish(socket, dest, target.game, energy.db(energy.left), energy.db(energy.right));
            energy = {};
            nextReport = now + reportPeriodMs;
        }
        if (now >= nextScan) {
            if (findTarget(requestedPid).pid != target.pid) break;
            nextScan = now + processScanMs;
        }
    }
    client->Stop();
    return hr;
}
}

int main(int argc, char** argv) {
    DWORD requestedPid = 0;
    if (argc == 3 && std::string_view(argv[1]) == "--pid") {
        char* end = nullptr;
        const auto pid = std::strtoull(argv[2], &end, 10);
        if (pid && pid <= MAXDWORD && *end == '\0') requestedPid = static_cast<DWORD>(pid);
    }
    if (argc != 1 && !requestedPid) {
        std::fputs("Usage: pc_audio_radar.exe [--pid PID]\n", stderr);
        return 2;
    }
    WSADATA wsa;
    if (WSAStartup(MAKEWORD(2, 2), &wsa) != 0) return 1;
    const auto socket = ::socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
    if (socket == INVALID_SOCKET || FAILED(CoInitializeEx(nullptr, COINIT_MULTITHREADED))) return 1;
    u_long nonblocking = 1;
    if (ioctlsocket(socket, FIONBIO, &nonblocking) != 0) return 1;
    sockaddr_in dest{};
    dest.sin_family = AF_INET;
    dest.sin_port = htons(radarPort);
    dest.sin_addr.s_addr = inet_addr(nanoAddress);
    const auto library = LoadLibraryExW(L"Mmdevapi.dll", nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32);
    const auto activate = library
        ? reinterpret_cast<ActivateAudio>(
            reinterpret_cast<void*>(GetProcAddress(library, "ActivateAudioInterfaceAsync")))
        : nullptr;
    if (!activate) {
        publish(socket, dest, "error");
        std::fputs("Windows process audio loopback is unavailable.\n", stderr);
        return 1;
    }
    for (;;) {
        const auto target = findTarget(requestedPid);
        if (!target.pid) {
            publish(socket, dest, "idle");
            if (requestedPid) return 0;
            Sleep(processScanMs);
            continue;
        }
        const auto hr = capture(activate, target, requestedPid, socket, dest);
        if (FAILED(hr)) {
            publish(socket, dest, "error");
            std::fprintf(stderr, "WASAPI process loopback failed: 0x%08lx\n",
                         static_cast<unsigned long>(hr));
            return 1;
        }
    }
}
