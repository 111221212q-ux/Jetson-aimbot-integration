# PC capture input

The selectable932→416 mode uses the same private-link pipeline with explicit
geometry and an original416 model; its complete contract and measured limits are
in[pc-416-mode.md](pc-416-mode.md). The following native640 details describe the
640 option, which remains selectable.


The Windows sender copies a central640×640 region from a native2560×1440 DXGI
desktop surface into one of three staging textures before CPU readback. Pixel coordinates
are x=960…1599,y=400…1039. BGRA→BGR removes alpha only: there is no resizing,
chroma subsampling, quantization or lossy video encoding. The remaining desktop is
not transmitted. Detection uses the existing640 FP16 engine and label contract.

Only the selected game's foreground2560×1440 client area qualifies. Switching to
another app, a different resolution or an unavailable surface pauses capture.
Desktop/replay benchmarks are marked separately and rejected by the production
receiver. An output/display change recreates DXGI resources and rechecks geometry.

## Running and switching

### Portable zero-dependency client (recommended on a new PC)

On a Windows PC without Python, Git, or a C++ compiler, download `display-link.zip` directly from the Nano USB console (`http://192.168.55.1:8765/download/display-link.zip`). The archive bundles a relocatable Python 3.10 runtime (with Tk for the status panel), `numpy`, `zstandard`, `isal`, the prebuilt SSSE3 `pc_filter.dll` (handling both planar prediction and BGRA/RGBA→BGR packing without OpenCV), the capture/status scripts, and double-click `.bat` launchers:

- `1-临时启动.bat` (`scripts/pc_client.ps1 -Action Run`): runs the capture sender and status panel in the foreground without registering scheduled tasks.
- `2-安装开机自启.bat` (`scripts/pc_client.ps1 -Action Install`): registers and starts `DisplayStream` and `DisplayStatus` as per-user logon tasks.
- `3-连接诊断.bat` (`scripts/pc_client.ps1 -Action Doctor`): runs `scripts/pc_doctor.py` to check USB link reachability, display resolution match, DLL status, and background task state.
- `5-卸载开机自启.bat` (`scripts/pc_client.ps1 -Action Uninstall`): removes both scheduled tasks.

To rebuild the portable archive on a Windows development machine:

```powershell
python scripts/build_pc_portable.py
```

The sender follows the Nano console's published slot code, geometry, and configured desktop resolution (`1920×1080`, `2560×1440`, or `3840×2160`) automatically, and `--monitor auto` selects the attached unrotated output matching the configured desktop resolution.

### Repository source setup

On Windows from a cloned repository, create the isolated environment (or let `scripts/pc_client.ps1 -Action Install` bootstrap it automatically):

```powershell
python -m venv build/tools/pc-capture-venv
build/tools/pc-capture-venv/Scripts/python.exe -m pip install -r scripts/requirements-pc.txt
scripts/pc_client.ps1 -Action Install
```

The per-user logon task `DisplayStream` starts at logon, uses
`pythonw.exe`, ignores duplicate starts and restarts after failures. It follows the
Nano console's published slot code, desktop resolution, and saved input source; the
program itself holds no game or executable name. It does not capture while the
console selects the capture card. A game must occupy the foreground to send.
`scripts/pc_client.ps1 -Action Run|Install|Start|Stop|Status|Doctor|Uninstall` manages both the sender and status panel (`scripts/pc_sender.ps1` remains available for sender-only management). Status and bounded recent
frame metrics are stored at `build/pc-input/sender-status.json`.

`Install` builds the native SSSE3 `pc_filter.dll` (planar predictor + `bgra_to_bgr` packing) when `g++.exe` and source files are available.
The NumPy/OpenCV fallback produces byte-identical frames. No global Python, display,
mouse mapping, USB identity, firewall or clock-governor settings are changed.
The x86 native predictor dispatches SSSE3 at runtime; CRC32 optionally uses ISA-L
with a zlib fallback. The sender requests ordinary Normal process priority and
writes diagnostics through one bounded background worker. Measured local gains,
unchanged packet bytes and end-to-end limits: pc-preparation-latency.md.

In the USB console, select **电脑抓屏 · 原生640无损**, a640 model and
**中心原像素裁剪**, then save/apply. The input switch preserves the capture card's
device/format/size/FPS and the current control preferences. Source and completed
inference FPS, source connectivity and timestamp-to-result P50/P95 appear in the
console. When the game is out of focus, zero input FPS is expected.

The current sender endpoint is192.168.55.1:18804. CLI `--host/--port` and profile
`capture.pc.port` must agree; the GUI uses this endpoint. This is a private USB
link, with receiver peer192.168.55.100. No listener is opened on the campus/Wi-Fi
interfaces. The sender's auto-profile queries use the existing console on8765.

## Pipeline and bounds

DXGI desktop frames are released after scheduling the GPU copy. The capture
thread polls staging textures without waiting for the GPU and publishes the newest
completed frame. A full staging pool skips the incoming capture and reuses a
texture only when its copy has completed. A half-millisecond high-resolution
timer polls pending copies between desktop updates, keeping frame delivery
independent of the next presentation.

The immutable capture slot, encoded slot and Nano decoded slot each retain only
their newest frame. Four independent160-row stripes use reversible B−G/G/R−G
decorrelation and horizontal modulo256 differences, followed by zstd level1.
Persistent encoder/decoder workers overlap CPU work with transport/inference.
Incompressible frames fall back to raw BGR. CRC32 covers reconstructed BGR,
not compressed bytes. Every acknowledged decoded frame has passed its pixel CRC.

NPC1 has a96-byte network-order header; `scripts/pc_protocol.py` and
`src/io/pc_protocol.h` define its layout. Kind1…6 denotesPING/PONG/HELLO/FRAME/
ACK/STATUS. Codecs0…4 denote raw BGR, zstd BGR, zstd XOR against the last decoded
ACK base, zstd predicted rows, and four zstd predicted stripes. The four-stripe
payload starts with four uint32 compressed sizes, then the independent frames.
Each stripe declares exactly307200 decompressed bytes and a bounded zstd window.
The receiver checks game identity, geometry, lengths, monotonic sequence, fixed
negotiated clock mapping, bounded decompression and reconstructed CRC before ACK.

The sender uses DXGI LastPresentTime/QPC; eight PING samples select the minimum
RTT clock-offset estimate. After the initial negotiation, it distributes the eight
samples across frame exchanges at a nominal half-second cadence and reports uncertainty.
Only up to10ms uncertainty is accepted. One unacknowledged frame bounds queued
network work. A partial I/O operation times out after one second; target expiry
does not wait for this I/O timeout.

A quiet foreground scene retains its session with clock heartbeats, sends no
duplicate frame and lets target deadlines expire. The sender waits for a fresh
capture before opening a replacement session, preventing idle reconnect loops.
Console profile queries bypass Windows proxy discovery for the private endpoint;
one local request took47ms rather than approximately5s through discovery.

Published targets carry a separate source deadline and connection epoch. Both
the1kHz control tick and automatic-fire path reject an expired or replaced
source. The estimator retains its publication-time semantics. Reconnect/epoch
changes reset tracking state. Missing PC input leaves physical mouse passthrough
running. PC-source startup does not resolve or require a camera device; camera
and video-file sources retain their device/path validation. A frame that expires
during inference cannot publish a new target.

The generic source-age budget is40ms, two periods of the existing50FPS source.
For the measured native PC deployment,60ms allows three such periods and covers
the observed processing tail; it is a freshness ceiling, never a deliberate wait.
The GUI accepts1…200ms, bounded by the existing target-staleness limit. A smaller
budget discards more frames; it does not make encoding or inference faster.

Native2K displacements and box sizes are divided by1440/1080 before entering
calibrated controller units, so saved sensitivity, lock gates and velocity caps
retain their meaning. FOV radius and fixed aim offsets remain native source
pixels. The model still sees every640×640 native pixel. Source aspect ratios must
match. The ADS PC calibration has channel42.3ms/MAD5.3ms; adding the measured
normal processing estimate13.03ms gives operating delay55.3ms. The raw channel
readout pauses inference and must not be confused with this operating estimate.
Timestamp-to-result age does not measure mouse input→game rendering→display
latency. Measurement method and bounded response preferences: pc-recalibration.md.

CUDA Graph captures fixed-device preprocessing, TensorRT enqueue and fixed-pinned
output copy. The variable host image copy remains outside the graph. TensorRT is
warmed before capture, and unsupported capture falls back to direct enqueue.
The network source stamps its actual successful source-frame period, rather than
assuming that120 requested FPS implies120 useful detections per second.

## Reproducible evidence

Measurements on this PC/Orin/USB2 link, not universal throughput promises:

| Measurement | Result |
|---|---:|
| Private USB TCP throughput / RTT median |308.3Mbps /0.513ms|
| Uncompressed640 BGR at120FPS |1179.6Mbps required|
| Alternating-frame direct preprocessing/TRT/copy P50/P95 |13.861 /14.195ms|
| Same-frame CUDA Graph P50/P95 |13.049 /13.392ms; output bit exact|
| Foreground game four-stripe transport active interval |61.0FPS;804 distinct CRCs|
| That transport source age P50/P95 / decode P50 |26.462 /33.827ms /2.073ms|
| Continuous88s full-game soak,44 two-second windows |median63.38FPS;48.74…76.90FPS|
| Window source→result P50, median across those windows |39.39ms|
| Window source→result P95, median / highest window |46.95 /54.20ms|
| One steady resource sample |CPU15.5%,GPU96%,RAM2.71GB,chip63.94°C|

Windows containing foreground pauses and reconnects can report42–44FPS;
continuous frame intervals in that sample averaged53FPS. The44-window soak above
uses one uninterrupted epoch and excludes its first warm-up window. Its final
cumulative received count was16382, with zero CRC errors. Whole-run averages,
active transport FPS and useful inference FPS are different quantities. Static
desktop115FPS transport samples cannot establish dynamic game throughput.
Model-only graph performance is roughly76FPS; it is not full-system FPS.

The four-stripe sender/receiver first-frame SHA-256 both equalled
`de0ed94e4956924c6fc2101514246a41a93e452eaf714922504e0f362d03e123`.
Game results depend on exact scene entropy and PC game load. USB2 lossless delivery
can exceed50FPS here but cannot guarantee50FPS in every window. A faster physical transport is needed if
the bandwidth floor dominates; raising Nano GPU utilization cannot remove it.

Build/test commands on Nano:

```bash
bash scripts/compile.sh
g++ -O3 -std=c++17 -Isrc scripts/test/pc_protocol_test.cpp -o /tmp/pc-protocol-test
/tmp/pc-protocol-test
g++ -O3 -std=c++17 -Isrc scripts/test/pc_decode_test.cpp src/io/pc_filter.cpp -lzstd -pthread -o /tmp/pc-decode-test
/tmp/pc-decode-test
g++ -O3 -std=c++17 -Isrc $(pkg-config --cflags opencv4) scripts/test/pc_reader_probe.cpp src/io/pc_filter.cpp $(pkg-config --libs opencv4) -lzstd -lz -pthread -o /tmp/pc-reader-probe
/tmp/pc-reader-probe --port 18805 --expected-game 1 --seconds 30
```

While that isolated probe is listening, run Windows
`build/tools/pc-capture-venv/Scripts/python.exe scripts/test/pc_stream_check.py`.
It covers wrong geometry/game/benchmark, oversize payload, bad CRC/codec, future
timestamp, clock-map changes, decompression size, wrong XOR base, stale/fresh
frames, duplicate sequence and partial-disconnect/reconnect. Run
`python -m unittest discover -s scripts/test -p 'test_*.py'` with the isolated
environment. Native filter/decoder tests cover constants, byte ramps, seeded
noise, bounds and corrupt stripes. Native control tests reject expired/disconnected
source corrections while keeping fresh network and legacy camera behavior.
The actual Windows sender also sends one frame followed by2.3s of heartbeat-only
idle in that test; the session stays open without duplicate frames. A deployed
scheduled-task stop/start invalidated the source epoch, resumed new decoded frames
and retained the same Nano process PID and original assistance setting.

`scripts/test/pc_replay_bench.py IMAGE --filtered` exercises a separate SIM/probe
port; `--noise` tests incompressible fallback. It refuses the production18804
port. Use `--slow-ms 50` on the probe to exercise newest-slot overwrite and held
frame immutability. No replay fixture is admitted to a production game session.
Arena `eval ff_pi_acc`, `integrate ff_pi_acc`, `fps_eval ff_pi_acc` (clean and
drop_p=.12) and `selftest` preserve the unchanged control law's evaluation groups.

The console HTTP response, static JavaScript syntax, valid source save/apply and
invalid budget rejection are verified. Interactive browser verification is
incomplete: the in-app browser binding timed out and Windows Computer Use was
stopped with the physical Escape key. No further window input was sent afterward.

## Rollback

Select **USB 采集卡** and save/apply in the console. Stop the PC sender with
`scripts/pc_sender.ps1 -Action Stop`. Camera geometry and sensitivity remain saved.
The predeployment source/binary/profile snapshot on Nano is
`/home/nvidia/projects/Jetson-aimbot/build/pc-input/before`.
Binary rollback is an atomic replacement from its `bin/aimbot` copy followed by a
console restart of the selected game. Restore a profile only if explicitly
discarding settings changed after that snapshot; a source-only switch preserves
those newer preferences. The sender task is removable with `-Action Uninstall`.
