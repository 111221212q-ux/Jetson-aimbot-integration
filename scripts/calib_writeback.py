#!/usr/bin/env python3
"""Atomically persist calibrated delay_ms and calibration telemetry to a game profile."""
from __future__ import annotations

import argparse
import copy
import json
import math
import os
from pathlib import Path
import tempfile

MIN_SAFE_DELAY_MS = 20.0
MAX_DELAY_MS = 120.0
JITTER_MARGIN_MS = 4.0
MIN_SPEED = 1
MAX_SPEED = 10000


def _validate_speed(value: int | None, name: str) -> int | None:
    if value is None or value == 0:
        return None
    if type(value) is not int or not (MIN_SPEED <= value <= MAX_SPEED):
        raise ValueError(f"Invalid {name}: {value}")
    return value


def compute_safe_delay(channel_ms: float, proc_ms: float) -> tuple[float, float]:
    """Return (operating_estimate_ms, safe_delay_ms) from raw channel and processing latency."""
    if not math.isfinite(channel_ms) or channel_ms <= 0 or channel_ms > MAX_DELAY_MS:
        raise ValueError(f"Invalid channel_ms: {channel_ms}")
    if not math.isfinite(proc_ms) or proc_ms < 0 or proc_ms > MAX_DELAY_MS:
        raise ValueError(f"Invalid proc_ms: {proc_ms}")
    operating = round(channel_ms + proc_ms, 1)
    safe = round(channel_ms + proc_ms + JITTER_MARGIN_MS, 1)
    safe = max(MIN_SAFE_DELAY_MS, min(MAX_DELAY_MS, safe))
    return operating, safe


def atomic_write_preserving_meta(path: Path, data: dict) -> None:
    st = path.stat() if path.exists() else None
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        if st is not None:
            try:
                os.chmod(tmp, st.st_mode & 0o777)
            except OSError:
                pass
            if hasattr(os, "chown"):
                try:
                    os.chown(tmp, st.st_uid, st.st_gid)
                except OSError:
                    pass
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def apply_calibration(
    profile_path: Path,
    channel_ms: float,
    proc_ms: float,
    *,
    mad_ms: float | None = None,
    readings: int | None = None,
    stop_ms: float | None = None,
    onset_ms: float | None = None,
    x_ms: float | None = None,
    y_ms: float | None = None,
    sample_interval_ms: float | None = None,
    speed_mode: str = "hip",
    speed_x: int | None = None,
    speed_y: int | None = None,
    px_per_count_x: float | None = None,
    px_per_count_y: float | None = None,
) -> dict:
    operating_ms, delay_ms = compute_safe_delay(channel_ms, proc_ms)
    if speed_mode not in ("hip", "ads"):
        raise ValueError(f"Invalid speed_mode: {speed_mode}")
    valid_sx = _validate_speed(speed_x, "speed_x")
    valid_sy = _validate_speed(speed_y, "speed_y")
    data = json.loads(profile_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or "engine" not in data:
        raise ValueError(f"Not a valid game profile: {profile_path}")

    cap = data.get("capture") or {}
    source = cap.get("source", "camera")
    data["delay_ms"] = delay_ms
    speed_key = "ads_speed" if speed_mode == "ads" else "speed"
    updated_speed: list[int] | None = None
    if valid_sx is not None or valid_sy is not None:
        current_pair = list(data.get(speed_key) or [100, 100])
        if len(current_pair) != 2:
            current_pair = [100, 100]
        if valid_sx is not None:
            current_pair[0] = valid_sx
        if valid_sy is not None:
            current_pair[1] = valid_sy
        data[speed_key] = current_pair
        updated_speed = current_pair

    source_tuning = copy.deepcopy(data.get("source_tuning") or {})
    slot = dict(source_tuning.get(source) or {})
    slot["delay_ms"] = delay_ms
    if isinstance(data.get("control"), dict):
        slot["control"] = copy.deepcopy(data["control"])
    if isinstance(data.get("speed"), list) and len(data["speed"]) == 2:
        slot["speed"] = list(data["speed"])
    if isinstance(data.get("ads_speed"), list) and len(data["ads_speed"]) == 2:
        slot["ads_speed"] = list(data["ads_speed"])
    source_tuning[source] = slot
    data["source_tuning"] = source_tuning

    cal = dict(data.get("calibration") or {})
    pc = cap.get("pc") or {}
    shape = (data.get("contract") or {}).get("input", {}).get("shape")
    model_side = shape[2] if isinstance(shape, list) and len(shape) >= 4 else None
    if source == "pc":
        in_size = pc.get("input_size") or model_side
        crop_size = pc.get("crop_size")
        if in_size and crop_size:
            scene = f"{profile_path.stem.upper()} · PC {crop_size}→{in_size} 自动标定"
        else:
            scene = f"{profile_path.stem.upper()} · PC 自动标定"
        if in_size:
            cal["input"] = [in_size, in_size]
        if crop_size:
            cal["native_roi_size"] = crop_size
    elif source == "obs":
        obs = cap.get("obs") or {}
        obs_fps = obs.get("fps", 120)
        if model_side:
            scene = f"{profile_path.stem.upper()} · OBS UDP {model_side}×{model_side}@{obs_fps} 自动标定"
            cal["input"] = [model_side, model_side]
            cal["native_roi_size"] = model_side
        else:
            scene = f"{profile_path.stem.upper()} · OBS UDP 自动标定"
    else:
        cam_w, cam_h, cam_fps = cap.get("width"), cap.get("height"), cap.get("fps")
        if cam_w and cam_h and cam_fps:
            scene = f"{profile_path.stem.upper()} · CAMERA {cam_w}×{cam_h}@{cam_fps} 自动标定"
        else:
            scene = f"{profile_path.stem.upper()} · CAMERA 自动标定"
        if model_side:
            cal["input"] = [model_side, model_side]
        cal.pop("native_roi_size", None)

    cal["scene"] = scene
    cal["engine"] = data.get("engine")
    cal["source"] = source
    cal["channel_delay_ms"] = round(channel_ms, 1)
    if mad_ms is not None and math.isfinite(mad_ms) and mad_ms >= 0:
        cal["channel_mad_ms"] = round(mad_ms, 1)
    if readings is not None and readings > 0:
        cal["channel_readings"] = int(readings)
    if stop_ms is not None and math.isfinite(stop_ms) and stop_ms >= 0:
        cal["stop_edge_median_ms"] = round(stop_ms, 1)
    if onset_ms is not None and math.isfinite(onset_ms) and onset_ms >= 0:
        cal["start_edge_median_ms"] = round(onset_ms, 1)
    if (
        x_ms is not None and y_ms is not None
        and math.isfinite(x_ms) and math.isfinite(y_ms)
        and x_ms >= 0 and y_ms >= 0
    ):
        cal["per_axis_tail_median_ms"] = {"X": round(x_ms, 1), "Y": round(y_ms, 1)}
    if sample_interval_ms is not None and math.isfinite(sample_interval_ms) and sample_interval_ms > 0:
        cal["sample_interval_ms"] = round(sample_interval_ms, 2)
    cal["processing_ms_estimate"] = round(proc_ms, 4)
    cal["operating_delay_ms_estimate"] = operating_ms
    cal["jitter_margin_ms"] = round(delay_ms - operating_ms, 1)
    cal["delay_ms"] = delay_ms
    cal["ads_speed"] = data.get("ads_speed", cal.get("ads_speed"))
    cal["speed"] = data.get("speed", cal.get("speed"))
    if (
        px_per_count_x is not None and px_per_count_y is not None
        and math.isfinite(px_per_count_x) and math.isfinite(px_per_count_y)
        and px_per_count_x > 0 and px_per_count_y > 0
    ):
        ppc_pair = [round(px_per_count_x, 4), round(px_per_count_y, 4)]
        cal["source_px_per_count"] = ppc_pair
        if isinstance(cal.get(speed_mode), dict):
            sub = dict(cal[speed_mode])
            sub["source_px_per_count"] = ppc_pair
            cal[speed_mode] = sub
    cal["measurement"] = (
        f"Channel measured while inference is paused ({round(channel_ms, 1)} ms). "
        f"Operating estimate adds normal processing P50 ({round(proc_ms, 2)} ms) -> {operating_ms} ms; "
        f"profile applies {delay_ms} ms with jitter margin and 20 ms design-band lower bound."
    )
    data["calibration"] = cal

    atomic_write_preserving_meta(profile_path, data)
    result: dict = {"operating_ms": operating_ms, "delay_ms": delay_ms}
    if updated_speed is not None:
        result["speed_mode"] = speed_mode
        result[speed_key] = updated_speed
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--channel-ms", type=float, required=True)
    parser.add_argument("--proc-ms", type=float, default=0.0)
    parser.add_argument("--mad-ms", type=float, default=None)
    parser.add_argument("--readings", type=int, default=None)
    parser.add_argument("--stop-ms", type=float, default=None)
    parser.add_argument("--onset-ms", type=float, default=None)
    parser.add_argument("--x-ms", type=float, default=None)
    parser.add_argument("--y-ms", type=float, default=None)
    parser.add_argument("--sample-interval-ms", type=float, default=None)
    parser.add_argument("--speed-mode", choices=("hip", "ads"), default="hip")
    parser.add_argument("--speed-x", type=int, default=None)
    parser.add_argument("--speed-y", type=int, default=None)
    parser.add_argument("--px-per-count-x", type=float, default=None)
    parser.add_argument("--px-per-count-y", type=float, default=None)
    args = parser.parse_args(argv)
    result = apply_calibration(
        args.profile,
        args.channel_ms,
        args.proc_ms,
        mad_ms=args.mad_ms,
        readings=args.readings,
        stop_ms=args.stop_ms,
        onset_ms=args.onset_ms,
        x_ms=args.x_ms,
        y_ms=args.y_ms,
        sample_interval_ms=args.sample_interval_ms,
        speed_mode=args.speed_mode,
        speed_x=args.speed_x,
        speed_y=args.speed_y,
        px_per_count_x=args.px_per_count_x,
        px_per_count_y=args.px_per_count_y,
    )
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
