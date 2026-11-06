# CS2 and APEX supplied models

These profiles use the user's local ONNX weights and Nano-built FP16 TensorRT10.3
engines. Both primary profiles select YOLO26m416 with PC932→416 centre capture;
CS2 also provides a YOLO26s416 option. The original640 profiles/engines remain
available as `cs2-legacy640` and `apex-legacy640` in the model selector.

## Explicit class order

| Model class ID | CS2 | APEX |
|---|---|---|
|0|ct_head (警头)|body (di, enemy person)|
|1|ct_body (警头身)|teammate (wo)|
|2|t_head (匪头)|down (daodi)|
|3|t_body (匪头身)|fake (excluded)|

The supplied CS2 metadata and sidecar agree on head/person order; the old model
has a different order and an extra `none` class. Default targets retain the
existing `t_head`50% and `t_body`65% policy. Change the selected targets to
ct_head/ct_body for the other faction; class IDs must not be carried over blindly.
Automatic fire, if separately enabled by the operator, includes only selected
ct/t target labels. Its body multiplier uses the selected faction's body class.

APEX retains the old enemy target's80% aim point under `body`, leaving teammate,
down and fake excluded. `fake` is the source label; its precise game semantics
are not empirically established. APEX model switching maps enemy↔body and retains
the operator's aim percentage/pixel offsets. Other label changes use the model's
explicit target defaults only when none of the old targets remain valid.

Each game's sensitivity, delay, control and feature switches remain its own.
Delta's39.6ms calibration is not copied to these games; the existing60ms beliefs
are retained pending game-specific physical measurement. No automatic firing or
recoil is enabled as part of this model installation.

## Weights and measured inference

| Candidate | ONNX SHA256 | Engine SHA256 |
|---|---|---|
|CS2 YOLO26m416|7825aabc09886f1867bcf600017ec463e875f7af3856593c6d308ed50437d221|5587e8963f0b1efbcce4fcac8e9827e578d0f0920a0e6e61fc27b2c9c4256101|
|CS2 YOLO26s416|c7b0d2cc84475407c918c93b7630d971553dfe753669770887adcbc57995b09a|6efd5a1813fc9dc1bb3859393783ae7a271828d1f2a49390129b86dc69d69894|
|APEX YOLO26m416|992c84c575515cf119ada6205a2446ba0dbc39769ea58df45632e3c0314066dd|f67be83155e0a5e703bfc1fe952328b55932e4de0488c60693dd3c3cbf36a9f8|

Engine full hashes are recorded in each profile's checked contract. Source inputs
are static float32[1,3,416,416], outputs float32[1,300,6], four classes, end2end.
RKNN files target a different accelerator; PyTorch pickle files and bundled macro
executables are not used. The96ONNX inventory includes24CS2 and72APEX files,
with19duplicate APEX copies. Model metadata and filenames do not establish actual
training quality, age, precision or recall.

TensorRT build flags: `--fp16 --memPoolSize=workspace:512
--builderOptimizationLevel=0 --timingCacheFile=fast-timing.cache --skipInference`.
The level3 cold-cache search was terminated after exceeding9minutes without an
engine; level0 conversion completes and is explicitly benchmarked rather than
assumed to achieve the most optimized timing.

With PC sending temporarily stopped and mouse passthrough running, trtexec with
CUDA Graph, no transfer,500ms warmup and2s/100minimum iterations measured:

| Engine | GPU median | P95 | Throughput |
|---|---:|---:|---:|
|CS2 YOLO26m416|10.7431ms|10.7958ms|93.0101qps|
|APEX YOLO26m416|10.7738ms|10.7988ms|92.7822qps|
|CS2 YOLO26s416|6.00281ms|6.01855ms|166.451qps|
|Current Delta416 reference|5.67706ms|6.04724ms|175.231qps|

These are isolated engine measurements, not gameplay FPS or end-to-end latency.
Concurrent Delta inference roughly doubles the new m-model's recorded compute
time, so that competing-load timing is not used as the isolated result. m is a
capacity choice, not a demonstrated accuracy winner over s.

## Verification and rollback

All three ONNX files pass the checker and CPU output shape/finiteness/class-ID
checks. Each engine completes24nativeSIM frames with USB output disabled. On
reused, unlabeled Delta pixels, APEX has8decoded boxes matching ONNX (minimum
IoU.9981), CS2s16boxes (minimumIoU.9952), and CS2m has no boxes above.05 in either
reference or native output. This establishes limited numerical/decoder behavior;
it is not a CS2/APEX accuracy test. No labeled per-game validation was supplied.

Backend tests cover class-order changes, selected-faction fire IDs, APEX semantic
target migration, retained offsets,416/640 geometry and cross-game rejection.
Browser fixture checks new/legacy switching, retained faction and invalid input.
Production deployment checks engine contracts, profile bounds and active Delta
session preservation; no native binary, mouse identity or controller law changes.

Evidence resides in Nano `build/cs2-apex-models/` and the workspace's
`build/cs2-apex-model-review/`. Select the legacy640 option and save/apply to
return to the original model. Matching profile/launcher/backend backups are
retained in the deployment's `build/cs2-apex-before-*` directory.
