#!/usr/bin/env python3
"""Atomically persist calibrated delay_ms and calibration telemetry to a game profile."""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import tempfile

MIN_SAFE_DELAY_MS = 20.0
MAX_DELAY_MS = 120.0
JITTER_MARGIN_MS = 4.0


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
) -> dict:
    operating_ms, delay_ms = compute_safe_delay(channel_ms, proc_ms)
    data = json.loads(profile_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or "engine" not in data:
        raise ValueError(f"Not a valid game profile: {profile_path}")

    data["delay_ms"] = delay_ms

    cal = dict(data.get("calibration") or {})
    pc = data.get("capture", {}).get("pc") or {}
    in_size = pc.get("input_size")
    crop_size = pc.get("crop_size")
    source = data.get("capture", {}).get("source", "camera")
    if in_size and crop_size:
        scene = f"{profile_path.stem.upper()} · {source.upper()} {crop_size}→{in_size} 自动标定"
    else:
        scene = f"{profile_path.stem.upper()} · {source.upper()} 自动标定"

    cal["scene"] = scene
    cal["engine"] = data.get("engine")
    cal["source"] = source
    if in_size:
        cal["input"] = [in_size, in_size]
    if crop_size:
        cal["native_roi_size"] = crop_size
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
    cal["measurement"] = (
        f"Channel measured while inference is paused ({round(channel_ms, 1)} ms). "
        f"Operating estimate adds normal processing P50 ({round(proc_ms, 2)} ms) -> {operating_ms} ms; "
        f"profile applies {delay_ms} ms with jitter margin and 20 ms design-band lower bound."
    )
    data["calibration"] = cal

    atomic_write_preserving_meta(profile_path, data)
    return {"operating_ms": operating_ms, "delay_ms": delay_ms}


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
    )
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
