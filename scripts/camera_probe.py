"""Probe attached V4L2 USB capture cards and select the lowest-latency mode."""
from __future__ import annotations

import re
import shutil
import subprocess

FORMAT_MAP = {'NV12': 'NV12', 'MJPG': 'MJPG', 'YUYV': 'YUY2', 'YUY2': 'YUY2'}
FORMAT_RANK = {'NV12': 3, 'MJPG': 2, 'YUY2': 1}
INTERNAL_PREFIXES = ('nvidia tegra', 'vi-output')
RES_NAMES = {
    (3840, 2160): '4K',
    (2560, 1440): '2K',
    (1920, 1080): '1080p',
    (1280, 720): '720p',
}


def mode_id(mode):
    """Canonical selector ID for a V4L2 mode dict."""
    return f"{mode['format']}:{mode['width']}x{mode['height']}:{mode['fps']}"


def mode_mjpeg_roi(fmt, fps):
    """Use CPU ROI decode only for legacy <=60fps MJPG; >=120fps uses HW NVDEC."""
    return fmt == 'MJPG' and fps < 120


def mode_label(mode, is_best=False):
    """Human-readable Chinese label describing resolution, FPS, and decode path."""
    res = RES_NAMES.get((mode['width'], mode['height']), f"{mode['width']}×{mode['height']}")
    fmt = mode['format']
    fps = mode['fps']
    if fmt == 'NV12':
        pipe = 'NV12 未压缩（零压缩直出）' if fps >= 120 else 'NV12 未压缩'
    elif fmt == 'YUY2':
        pipe = 'YUY2 未压缩'
    elif mode.get('mjpeg_roi', mode_mjpeg_roi(fmt, fps)):
        pipe = 'MJPG 局部 ROI 解码'
    else:
        pipe = 'MJPG 硬件解码 NVDEC'
    suffix = ' · 推荐最低延迟' if is_best else ''
    return f"{res} {fps} FPS · {pipe}{suffix}"


def _enrich_mode(mode, device, is_best=False):
    mjpeg_roi = mode_mjpeg_roi(mode['format'], mode['fps'])
    enriched = {
        'id': mode_id(mode),
        'device': device,
        'format': mode['format'],
        'width': mode['width'],
        'height': mode['height'],
        'fps': mode['fps'],
        'mjpeg_roi': mjpeg_roi,
    }
    enriched['label'] = mode_label(enriched, is_best=is_best)
    return enriched


def parse_devices(text):
    """Return external capture devices as [{'name': ..., 'device': '/dev/videoN'}]."""
    devices = []
    current_name = None
    seen_for_card = False
    for raw in (text or '').splitlines():
        line = raw.rstrip()
        if not line:
            current_name = None
            seen_for_card = False
            continue
        if not raw[0].isspace():
            current_name = line.rstrip(':').strip()
            seen_for_card = False
            continue
        node = line.strip()
        if not current_name or seen_for_card:
            continue
        if any(current_name.lower().startswith(prefix) for prefix in INTERNAL_PREFIXES):
            continue
        if re.fullmatch(r'/dev/video[0-9]+', node):
            devices.append({'name': current_name, 'device': node})
            seen_for_card = True
    return devices


def parse_formats(text):
    """Parse `v4l2-ctl --list-formats-ext` into supported mode dicts."""
    modes = []
    seen = set()
    fmt = None
    size = None
    for line in (text or '').splitlines():
        m_fmt = re.search(r"\[\d+\]:\s*'([A-Z0-9]{4})'", line)
        if m_fmt:
            fmt = FORMAT_MAP.get(m_fmt.group(1))
            size = None
            continue
        m_size = re.search(r'Size:\s+Discrete\s+(\d+)x(\d+)', line)
        if m_size:
            size = (int(m_size.group(1)), int(m_size.group(2)))
            continue
        m_fps = re.search(r'\(([0-9]+(?:\.[0-9]+)?)\s+fps\)', line)
        if m_fps and fmt and size:
            fps = int(round(float(m_fps.group(1))))
            if 1 <= fps <= 240:
                key = (fmt, size[0], size[1], fps)
                if key not in seen:
                    seen.add(key)
                    modes.append({
                        'format': fmt,
                        'width': size[0],
                        'height': size[1],
                        'fps': fps,
                    })
    return modes


def pick_best_mode(modes, device):
    """Pick the optimal UVC mode for Jetson Orin Nano ROI inference.

    Preference order:
    1. 1920x1080 MJPG at >=180 FPS (hardware NVDEC + nvvidconv zero-copy NV12 crop).
    2. 1920x1080 NV12 at highest FPS (uncompressed hardware nvvidconv zero-copy NV12 crop).
    3. 1920x1080 MJPG at >=30 FPS, highest FPS (NVDEC for >=120 FPS, CPU ROI decode below).
    4. 1920x1080 YUY2 at >=30 FPS, highest FPS.
    5. Highest FPS mode with both dimensions >=640 (preferring NV12 > MJPG > YUY2).
    """
    if not modes:
        return None
    full_hd = [m for m in modes if m['width'] == 1920 and m['height'] == 1080]
    mjpg_ultra = [m for m in full_hd if m['format'] == 'MJPG' and m['fps'] >= 180]
    nv12_1080 = [m for m in full_hd if m['format'] == 'NV12']
    if mjpg_ultra:
        best = max(mjpg_ultra, key=lambda m: m['fps'])
    elif nv12_1080:
        best = max(nv12_1080, key=lambda m: m['fps'])
    else:
        mjpg_1080 = [m for m in full_hd if m['format'] == 'MJPG' and m['fps'] >= 30]
        if mjpg_1080:
            best = max(mjpg_1080, key=lambda m: m['fps'])
        else:
            yuy2_1080 = [m for m in full_hd if m['format'] == 'YUY2' and m['fps'] >= 30]
            if yuy2_1080:
                best = max(yuy2_1080, key=lambda m: m['fps'])
            else:
                usable = [m for m in modes if m['width'] >= 640 and m['height'] >= 640]
                pool = usable or modes
                best = max(pool, key=lambda m: (m['fps'], FORMAT_RANK.get(m['format'], 0), m['width'] * m['height']))
    return {
        'device': device,
        'format': best['format'],
        'width': best['width'],
        'height': best['height'],
        'fps': best['fps'],
        'mjpeg_roi': mode_mjpeg_roi(best['format'], best['fps']),
    }


def curate_modes(modes, device, selected=None):
    """Build a concise, ranked list of practical capture modes for the UI."""
    if not modes:
        return []
    best_id = mode_id(selected) if selected else None
    hd_modes = [m for m in modes if m['width'] >= 1280 and m['height'] >= 720 and m['fps'] >= 30]
    pool = hd_modes or [m for m in modes if m['width'] >= 640 and m['height'] >= 640] or list(modes)

    # Keep top FPS for each (format, width, height), plus 120/60 FPS presets at 1080p/1440p.
    by_group = {}
    for m in pool:
        by_group.setdefault((m['format'], m['width'], m['height']), []).append(m)
    picked = []
    seen = set()
    for (fmt, w, h), items in by_group.items():
        items_sorted = sorted(items, key=lambda x: x['fps'], reverse=True)
        keep = [items_sorted[0]]
        if (w, h) in ((1920, 1080), (2560, 1440)):
            for target_fps in (240, 144, 120, 60):
                for it in items_sorted:
                    if it['fps'] == target_fps and it not in keep:
                        keep.append(it)
        for it in keep:
            mid = mode_id(it)
            if mid not in seen:
                seen.add(mid)
                picked.append(it)

    def sort_key(m):
        mid = mode_id(m)
        is_1080 = (m['width'] == 1920 and m['height'] == 1080)
        is_2k = (m['width'] == 2560 and m['height'] == 1440)
        return (
            mid == best_id,
            m['fps'] >= 120,
            is_1080 and m['format'] == 'NV12' and m['fps'] >= 120,
            is_1080 or is_2k,
            m['fps'],
            FORMAT_RANK.get(m['format'], 0),
            m['width'] * m['height'],
        )

    ranked = sorted(picked, key=sort_key, reverse=True)
    return [_enrich_mode(m, device, is_best=(mode_id(m) == best_id)) for m in ranked[:12]]


def find_mode(modes, device, wanted_id):
    """Find a probed mode by canonical ID and return its 6-key capture dict."""
    if not isinstance(wanted_id, str) or not wanted_id or not device:
        return None
    for m in (modes or []):
        mid = m.get('id') or mode_id(m)
        if mid == wanted_id:
            return {
                'device': device,
                'format': m['format'],
                'width': m['width'],
                'height': m['height'],
                'fps': m['fps'],
                'mjpeg_roi': bool(m.get('mjpeg_roi', mode_mjpeg_roi(m['format'], m['fps']))),
            }
    return None


def _default_run(argv):
    result = subprocess.run(
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=5,
    )
    if result.returncode:
        raise ValueError(result.stderr or result.stdout or 'v4l2-ctl failed')
    return result.stdout


def probe_camera(run=None):
    """Detect the active USB capture card and its best capture settings."""
    empty = {'ready': False, 'device': None, 'name': None, 'selected': None, 'modes': []}
    if run is None and not shutil.which('v4l2-ctl'):
        return empty
    runner = run or _default_run
    try:
        devices = parse_devices(runner(['v4l2-ctl', '--list-devices']))
    except (OSError, ValueError, subprocess.SubprocessError):
        return empty
    for entry in devices:
        try:
            modes = parse_formats(runner(['v4l2-ctl', '-d', entry['device'], '--list-formats-ext']))
        except (OSError, ValueError, subprocess.SubprocessError):
            continue
        selected = pick_best_mode(modes, entry['device'])
        if selected:
            return {
                'ready': True,
                'device': entry['device'],
                'name': entry['name'],
                'selected': selected,
                'modes': curate_modes(modes, entry['device'], selected),
            }
    return empty
