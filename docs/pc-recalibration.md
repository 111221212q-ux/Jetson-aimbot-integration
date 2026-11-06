# PC feedback calibration and moving-target preferences

The Delta ADS calibration uses the same game sensitivity, mouse DPI and held-right
scope magnification. The operator holds both side buttons for five seconds while
aiming at a stationary textured wall, releases only the side buttons when the
excitation starts, and keeps ADS and the physical mouse still through the round.
All eight X/Y excitation segments produced accepted measurements.

| Quantity | Value |
|---|---:|
| Channel delay, median of eight tail readings |42.3ms|
| Tail MAD |5.3ms|
| Start-edge median / stop-edge median |50.4 /53.2ms|
| X / Y tail medians |44.7 /40.1ms|
| Median sample interval |16.75ms, approximately60FPS|
| Normal inference processing estimate |13.02755ms|
| Operating delay estimate |round(42.3+13.02755,1)=55.3ms|

Native calibration pauses inference and measures the channel delay. Its raw42.3ms
readout must therefore be distinguished from the operating delay. The processing
estimate is the median of20 normal processing-window P50 readings from the same
running PC input; calibration/idle windows are excluded. The55.3ms operating value
is an additive estimate, not a simultaneous physical measurement with inference
enabled. The measured42.3ms channel value also differs from source-capture→result
age, which omits the game responding to mouse input.

The profile records these quantities separately under `calibration` and uses55.3
for `delay_ms`. Saved physical sensitivity slots194/191 remain unchanged. The
law's bandwidth is proportional to1/L, so the78.2/55.3 ratio gives approximately
1.414 times the proportional response at the same response preference. The
integral contribution cap remains independently bounded.

## Bounded preference comparison

ADS preferences are response.90, integral cap.10, velocity feedforward1.00.
HIP preferences are1.00/.125/1.00. The integral cap.10 is the operator's concurrent
choice. Velocity feedforward raises the estimated moving-target velocity
contribution; it does not lower detection confidence or raise mouse sensitivity.

The comparison uses the unchanged `FFPiAccLaw`,.52 reference pixels/count,1ms
control tick,2reference pixels/ms speed limit,.5pixel observation noise and the
five standard arena scenarios. Nominal contexts use true delay55.3ms,60FPS,
drop probability0/.12 and seeds1/2/3. Stress contexts cover true delays35.3/55.3/
75.3ms, believed sensitivity ratios.7/1/1.3,FPS50/60/75 and drop0/.12:54 combinations
with seeds4/5. No common scenario, simulator or control-law implementation is
changed to accommodate the preferences.

| Nominal simulated configuration |Moving RMSE /reference pixels|Worst step overshoot /pixels|Worst settling /ms|
|---|---:|---:|---:|
| Belief78.2,response.9,I.1,FF.9 |20.831|4.637|783.0|
| Belief55.3,response.9,I.1,FF.9 |11.016|3.099|396.3|
| Belief55.3,response.9,I.1,FF1 |10.350|3.228|393.0|

The chosen FF1 setting improves mean stress-context moving RMSE13.751→13.310
and worst-context moving RMSE26.238→23.833. Worst step overshoot changes44.283→
44.543pixels, below the.5pixel observation-noise allowance; worst settling1164.5→
1163ms. No candidate diverges. Response.95 and1 settings have larger worst
overshoot and some stress steps do not settle within the test window, so those
settings fail the selection rule despite better nominal response.

These are simulated comparative results, not measured combat accuracy or a claim
of globally optimal gains. Actual moving-target assessment is pending operator
feedback. Source freshness60ms, model/labels, native640 geometry, target order and
mouse mapping remain independent of this comparison.

## Applying, verifying and reverting

The console saves only operator-edited fields, including nested control/auto-fire/
capture fields. Arrays such as target order are replaced only when edited. A
loaded form's baseline is an immutable clone. External profile/calibration updates
refresh an unedited form; an edited form keeps its draft and submits its actual
changes. Editing the integral cap cannot overwrite a newer delay or FF preference.
Refresh an already open browser page once to load this form logic.

FF is saved as a partial profile change and applied through the loopback hot
parameter `ff_scale=1`, verified by its runtime log. The Nano PID is unchanged,
so the hot update does not restart mouse passthrough. The operating delay is also
saved in the profile; subsequent normal launches read55.3ms.

Verification commands:

```powershell
node --check webui/nano_static/app.js
node scripts/test/config_diff_test.js
build/tools/pc-capture-venv/Scripts/python.exe -m unittest discover -s scripts/test -p 'test_*.py'
build/tools/pc-capture-venv/Scripts/python.exe -m arena.eval ff_pi_acc
build/tools/pc-capture-venv/Scripts/python.exe -m arena.integrate ff_pi_acc
build/tools/pc-capture-venv/Scripts/python.exe -m arena.fps_eval ff_pi_acc
build/tools/pc-capture-venv/Scripts/python.exe -m arena.selftest
```

Physical logs, measurement derivation, exact candidate/context definitions and
comparison JSON are retained at `build/pc-recalibration/` on the workspace PC.
The Nano has the physical measurement metadata under the same relative directory.
Interactive browser operation is not used for this verification; form intent is
tested directly in JavaScript and partial-save preservation through the backend.

Revert FF to.9 by saving that field and sending `ff_scale=.9` to the existing
loopback hot channel, or save/apply through the console. Restoring78.2ms is a
rollback to the capture-card delay belief, not an updated PC measurement. The
profile's measured channel and processing fields should remain distinct.
