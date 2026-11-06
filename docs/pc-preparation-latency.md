# Native PC preparation latency

The native640 lossless sender uses the same source timestamps, four-stripe zstd
wire format, reconstructed IEEE CRC32, foreground/geometry checks, latest-frame
slots and source deadlines as described in pc-input.md. Control preferences and
the Nano mouse/AI process are independent of this preparation optimization.

## Implementation

- The color/row predictor uses runtime-dispatched SSSE3 on supported x86 CPUs.
  Sixteen BGR pixels are deinterleaved into B−G/G/R−G vectors; horizontal byte
  differences are modulo256 and reset at each row. Scalar and NumPy fallbacks
  retain identical bytes. ARM decoding uses its existing NEON implementation.
- CRC32 can use `isal.isal_zlib.crc32`, with the standard-library zlib function
  as fallback. Its IEEE polynomial, seed and incremental behavior are verified
  against zlib. Compression remains zstd; no color precision is discarded.
  The acceleration package's API/platform contract is documented by
  [python-isal](https://github.com/pycompression/python-isal).
- A scheduled sender requests ordinary Windows process priority (`0x20`, Normal).
  The observed inherited scheduled-task priority was BelowNormal. Capture does
  not request AboveNormal, High or realtime priority, or change game/process,
  power-governor, fan or GPU clock settings.
- Diagnostic JSON writes use one worker and at most one in-flight write. Slow
  storage skips an intermediate diagnostic update instead of queueing writes on
  the network thread. Shutdown flushes diagnostics after the worker finishes.
- The installer compiles the optional native DLL into a staging filename, then
  stops only the Windows sender and retries its replacement while the old DLL
  handle is released. On replacement failure it restores the existing task.

## Measurements and definitions

The source stamp is the original DXGI LastPresentTime/QPC. Additional stamps
partition source→CPU raw image, raw image→encoder start, filtering/compression,
CRC/publish, and encoded-image→send. These stamps never replace the source stamp.
Their per-frame sum equals source→send time. Existing image constructors and
readers without these optional stamps remain compatible.

`nano_header_to_ack_ms` is Nano header-receipt→ACK-send duration. It includes
receiving the payload and decoding/checking it. Subtracting that duration from
PC send→ACK-return gives header/ACK transport plus PC scheduling overhead; it is
not a pure network RTT measurement. Individual stage medians are not additive
identities for the median of a whole pipeline.

Same-host microbenchmarks on identical native game crops:

| Operation | Scalar/stdlib reference | Accelerated |
|---|---:|---:|
| Predictor P50 |0.5042ms|0.0656ms|
| IEEE CRC32 P50 |0.4113ms|0.0402ms|
| Full four-stripe encode + CRC, alternating identical inputs P50 |4.2805ms|3.4731ms|
| Full encode + CRC P95 |5.1343ms|4.2134ms|

Every compressed payload and CRC in the encoder comparison is exactly equal.
The ratio above measures encoding/checking, not GPU capture or network time.

A separate Nano receiver on18805 compares120 identical-input pairs, with
randomized ordering. The reference uses the scalar DLL/zlib CRC/BelowNormal
test process; the candidate uses SSSE3/ISA-L CRC/Normal. Both use the default
65536-byte send buffer and the same exact codec4 compressed packets. Fixture
streams are benchmark-marked and rejected by the production game receiver.

| Fixed pixel input → validated ACK benchmark | Reference P50 | Candidate P50 |
|---|---:|---:|
| Encode and CRC preparation |4.2475ms|3.3520ms|
| Send→decoded/checked ACK return |16.5830ms|16.5635ms|
| Both stages together |20.8475ms|19.8840ms|
| Both stages P95 |22.0940ms|21.1870ms|

Mean paired difference is−0.9514ms; bootstrap95% interval is−1.1192…−0.7784ms.
All240 packets have identical per-pair payloads/CRCs, pass decoding and are
published by the isolated receiver. This fixture measurement starts at encoding
input; it does not include desktop GPU readback or production encoded-slot wait.

Ordinary priority also reduced source→send14.987→12.399ms in two consecutive
high-detail gameplay windows with median payloads500551/497877 bytes. Those
windows have different gameplay/rendering load, so this is supporting observation,
not a controlled global latency improvement. AboveNormal priority and enlarged
send buffers do not show a reproducible benefit and are not selected.

Live gameplay remains scene-dependent: one instrumented run has source→send
P50=9.125ms; another has13.290ms. The latter run's source→detection P50=40.427ms,
P95=52.159ms and effective inference59.13FPS. There is no demonstrated large,
scene-independent drop in total gameplay latency. Local encoding gains should
not be advertised as a reduction of the whole path by the same percentage.

## Remaining limits and checks

TCP transfer/decoding/ACK is effectively unchanged in the paired test. On this
USB link's measured308.3Mbps throughput,500000 bytes alone require approximately
13ms before decode/check/ACK overhead. A larger socket buffer and alternative
zstd parameter settings did not produce stable total-latency gains. Zstd level1,
four stripes, packet contents and bounded one-frame ACK operation remain in use.
A faster measured physical link is a separate possible improvement; no new
network listener or route is opened here.

Verification covers scalar/SSSE3/NumPy exactness, ARM filter/stripe decode,
known/random/seeded/incremental CRC compatibility and missing-accelerator fallback,
incompressible raw fallback, unchanged source stamps and phase sums, bounded
diagnostic publication under blocked storage,14 native protocol adversarial cases,
an actual-sender2.3-second idle heartbeat without duplicate frames, all44 Python
tests, JavaScript configuration-diff checks and all four standing arena groups.
The Nano service PID remains unchanged across the Windows sender deployment.

Reproduction inputs/scripts/results reside in `build/pc-latency2/` on the PC:
`filter_bench.py`, `crc_bench.py`, `encoder_ab.py`, `paired_transport.py` and their
JSON reports. The private receiver probe is `scripts/test/pc_reader_probe.cpp`.
Its current build command and bounds/CRC verification are in pc-input.md.
For initial Windows setup, install `scripts/requirements-pc.txt` and run
`scripts/pc_sender.ps1 -Action Install`.

Rollback copies the sender/codec/DLL files from `build/pc-latency2/before/` after
stopping the Windows task, then restarts that task. It need not restart Nano or
modify its game profile. Retain the current55.3ms calibrated delay belief unless
performing another physical calibration; a preparation microbenchmark is not
a new full-loop measurement.
