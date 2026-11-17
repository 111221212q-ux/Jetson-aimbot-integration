"""Locate a red-dot sight in a 128-pixel center crop of a video."""

import argparse
import csv
import json
import math
from pathlib import Path
import time

import cv2
import numpy as np


SIDE = 128
X_SEARCH_LIMIT = 10
Y_SEARCH_LIMIT = 44


def center_crop(frame):
    height, width = frame.shape[:2]
    if min(height, width) < SIDE:
        raise ValueError(f"Expected a frame at least {SIDE}×{SIDE} pixels")
    x, y = width // 2, height // 2
    half = SIDE // 2
    return frame[y-half:y+half, x-half:x+half]


def video_crops(path, wire_geometry=None):
    video = cv2.VideoCapture(str(path))
    try:
        if not video.isOpened():
            raise ValueError(f"Cannot read {path}")
        fps = video.get(cv2.CAP_PROP_FPS)
        if not math.isfinite(fps) or fps <= 0:
            raise ValueError(f"Invalid video frame rate for {path}")
        frame_number = 0
        while True:
            ok, frame = video.read()
            if not ok:
                break
            if wire_geometry:
                native_side, wire_side = wire_geometry
                height, width = frame.shape[:2]
                if min(height, width) < native_side:
                    raise ValueError(f"Expected footage at least {native_side} pixels wide and tall")
                x, y, half = width // 2, height // 2, native_side // 2
                wire = cv2.resize(frame[y-half:y+half, x-half:x+half], (wire_side, wire_side),
                                  interpolation=cv2.INTER_AREA)
                crop = center_crop(wire)
            else:
                crop = center_crop(frame)
            yield frame_number, frame_number * 1000 / fps, crop
            frame_number += 1
    finally:
        video.release()


def peak_position(heatmap):
    center = SIDE // 2
    x0, x1 = center - X_SEARCH_LIMIT, center + X_SEARCH_LIMIT + 1
    y0, y1 = center - Y_SEARCH_LIMIT, center + Y_SEARCH_LIMIT + 1
    search = heatmap[y0:y1, x0:x1]
    iy, ix = np.unravel_index(np.argmax(search), search.shape)
    x, y = x0 + ix, y0 + iy
    score = float(heatmap[y, x])
    if not math.isfinite(score):
        raise ValueError("Non-finite model output")
    # Subpixel centroid of the highest response, using the immediate neighbours.
    patch = heatmap[y-1:y+2, x-1:x+2]
    weights = np.maximum(patch - np.min(patch), 0)
    weight_sum = float(weights.sum())
    offsets = np.arange(-1, 2, dtype=np.float32)
    dx = float(weights.sum(axis=0) @ offsets) / weight_sum if weight_sum else 0
    dy = float(weights.sum(axis=1) @ offsets) / weight_sum if weight_sum else 0
    return x - center + dx, y - center + dy, score


class ReticleModel:
    def __init__(self, path, threshold=None):
        path = Path(path)
        if threshold is None:
            config = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
            threshold = config["threshold"]
        if not math.isfinite(threshold) or not 0 < threshold < 1:
            raise ValueError("Confidence threshold must be between 0 and 1")
        self.threshold = threshold
        self.net = cv2.dnn.readNetFromONNX(str(path))
        self.net.setPreferableBackend(cv2.dnn.DNN_BACKEND_OPENCV)

    def measure(self, crop):
        if crop.shape != (SIDE, SIDE, 3) or crop.dtype != np.uint8:
            raise ValueError("Expected a 128×128 BGR crop")
        self.net.setInput(cv2.dnn.blobFromImage(crop, scalefactor=1 / 255))
        heatmap = self.net.forward()
        if heatmap.shape != (1, 1, SIDE, SIDE):
            raise ValueError(f"Unexpected heatmap shape {heatmap.shape}")
        return peak_position(heatmap[0, 0])

    def predict(self, crop):
        x, y, score = self.measure(crop)
        if score < self.threshold:
            return None, None, score
        return x, y, score


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--video", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--threshold", type=float)
    args = parser.parse_args()
    cv2.setNumThreads(1)
    model = ReticleModel(args.model, args.threshold)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    timings = []
    found = 0
    with args.output.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(("frame", "time_ms", "offset_x_px", "offset_y_px", "confidence"))
        for frame, time_ms, crop in video_crops(args.video):
            start = time.perf_counter_ns()
            x, y, score = model.predict(crop)
            timings.append((time.perf_counter_ns() - start) / 1e6)
            found += x is not None
            writer.writerow((frame, round(time_ms, 3), x, y, round(score, 5)))
    if not timings:
        raise ValueError("The video contains no decoded frames")
    print(json.dumps({"frames": len(timings), "found": found,
                      "inference_ms_p95": round(float(np.percentile(timings[1:] or timings, 95)), 3)}))


if __name__ == "__main__":
    main()
