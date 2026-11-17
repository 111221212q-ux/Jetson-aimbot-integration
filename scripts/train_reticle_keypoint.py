"""Train an ONNX reticle heatmap using labelled video frames and negative captures."""

import argparse
import csv
import json
from pathlib import Path
import time

import cv2
import numpy as np
import onnx
from onnx import TensorProto, helper, numpy_helper

from reticle_keypoint import ReticleModel, SIDE, X_SEARCH_LIMIT, Y_SEARCH_LIMIT, center_crop, video_crops


KERNEL = 9
HIDDEN = 8
PATCH = KERNEL // 2
SEED = 42


def load_labels(path):
    with path.open(encoding="utf-8-sig", newline="") as file:
        return {int(row["frame"]): (float(row["screen_dx_px"]), float(row["screen_dy_px"]))
                for row in csv.DictReader(file)}


def negative_crops(path, wire_geometry=None):
    side = 416
    pixels = side * side * 3
    count, remainder = divmod(path.stat().st_size, pixels)
    if remainder or not count:
        raise ValueError(f"Expected packed 416×416 BGR frames in {path}")
    frames = np.memmap(path, mode="r", dtype=np.uint8, shape=(count, side, side, 3))
    if wire_geometry:
        return [center_crop(frame).copy() for frame in frames]
    # The archived 416 crops cover 932 screen pixels, so restore their scale
    # before constructing the 128-pixel negative examples.
    half = round((SIDE / 2) * (416 / 932))
    mid = side // 2
    return [cv2.resize(frame[mid-half:mid+half, mid-half:mid+half], (SIDE, SIDE))
            for frame in frames]


def hard_negative_centers(crop, count):
    center = SIDE // 2
    x, y = center - 10, center - 44
    tile = crop[y:y+89, x:x+21].astype(np.float32)
    strength = tile[:, :, 2] - np.maximum(tile[:, :, 1], tile[:, :, 0])
    for _ in range(count):
        iy, ix = np.unravel_index(int(np.argmax(strength)), strength.shape)
        yield x + ix, y + iy
        strength[max(0, iy-3):iy+4, max(0, ix-3):ix+4] = -256


def training_examples(positives, negatives, rng):
    samples, labels = [], []

    def add(crop, x, y, value):
        roi = crop[y-PATCH:y+PATCH+1, x-PATCH:x+PATCH+1].transpose(2, 0, 1)
        samples.append(roi.reshape(-1))
        labels.append(value)

    for crop, (dx, dy) in positives:
        x, y = dx + SIDE // 2, dy + SIDE // 2
        for iy in range(round(y)-3, round(y)+4):
            for ix in range(round(x)-3, round(x)+4):
                distance2 = (ix-x)**2 + (iy-y)**2
                add(crop, ix, iy, np.exp(-distance2 / (2 * .85**2)))
        for ix, iy in hard_negative_centers(crop, 8):
            if (ix-x)**2 + (iy-y)**2 > PATCH**2:
                add(crop, ix, iy, 0)

    for crop in negatives:
        for x, y in hard_negative_centers(crop, 10):
            add(crop, x, y, 0)
        for _ in range(4):
            add(crop, int(rng.integers(54, 75)), int(rng.integers(20, 109)), 0)

    pixels = np.array(samples, dtype=np.float32) / 255
    targets = np.array(labels, dtype=np.float32)[:, None]
    # Balance the sparse peaks and include moderate exposure changes.
    weights = 1 + 14 * targets
    return pixels, targets, weights


def sigmoid(logits):
    return 1 / (1 + np.exp(-np.clip(logits, -30, 30)))


def train(examples, epochs, rng):
    pixels, targets, weights = examples
    width = pixels.shape[1]
    parameters = [
        rng.normal(0, (2 / width)**.5, (width, HIDDEN)).astype(np.float32),
        np.zeros((1, HIDDEN), dtype=np.float32),
        rng.normal(0, (2 / HIDDEN)**.5, (HIDDEN, 1)).astype(np.float32),
        np.full((1, 1), -1.0, dtype=np.float32),
    ]
    first_moment = [np.zeros_like(p) for p in parameters]
    second_moment = [np.zeros_like(p) for p in parameters]
    step = 0
    for _ in range(epochs):
        order = rng.permutation(len(pixels))
        for start in range(0, len(order), 256):
            batch = order[start:start+256]
            exposure = rng.uniform(.9, 1.1, (len(batch), 1)).astype(np.float32)
            x = np.clip(pixels[batch] * exposure, 0, 1)
            y, weight = targets[batch], weights[batch]
            w0, b0, w1, b1 = parameters
            linear = x @ w0 + b0
            hidden = np.maximum(linear, 0)
            error = (sigmoid(hidden @ w1 + b1) - y) * weight / weight.sum()
            hidden_error = (error @ w1.T) * (linear > 0)
            gradients = (x.T @ hidden_error, hidden_error.sum(axis=0, keepdims=True),
                         hidden.T @ error, error.sum(axis=0, keepdims=True))
            step += 1
            for p, g, mean, variance in zip(parameters, gradients, first_moment, second_moment):
                mean *= .9
                mean += .1 * g
                variance *= .999
                variance += .001 * g**2
                p -= .003 * (mean / (1-.9**step)) / (np.sqrt(variance / (1-.999**step)) + 1e-8)
    return parameters


def export_model(path, parameters):
    w0, b0, w1, b1 = parameters
    center = SIDE // 2
    margin = PATCH + 1  # Convolution radius and subpixel neighbourhood.
    top, left = center - Y_SEARCH_LIMIT - margin, center - X_SEARCH_LIMIT - margin
    bottom, right = SIDE-top+1, SIDE-left+1
    constants = {
        "crop_start": [top, left], "crop_end": [bottom, right], "crop_axes": [2, 3],
        "blue_index": [0], "green_index": [1], "red_index": [2],
        "output_pads": [0, 0, top, left, 0, 0, SIDE-bottom, SIDE-right],
    }
    color_constants = {
        "neutral_floor": 10/255, "color_gain": 255/40, "zero": 0, "one": 1,
    }
    initializers = [
        numpy_helper.from_array(w0.T.reshape(HIDDEN, 3, KERNEL, KERNEL), "conv0"),
        numpy_helper.from_array(b0.ravel(), "bias0"),
        numpy_helper.from_array(w1.T.reshape(1, HIDDEN, 1, 1), "conv1"),
        numpy_helper.from_array(b1.ravel(), "bias1"),
    ]
    initializers += [numpy_helper.from_array(np.asarray(value, dtype=np.int64), name)
                     for name, value in constants.items()]
    initializers += [numpy_helper.from_array(np.asarray(value, dtype=np.float32), name)
                     for name, value in color_constants.items()]
    graph = helper.make_graph([
        helper.make_node("Slice", ["crop", "crop_start", "crop_end", "crop_axes"], ["search"]),
        helper.make_node("Conv", ["search", "conv0", "bias0"], ["edges"],
                         kernel_shape=[KERNEL, KERNEL], pads=[PATCH] * 4),
        helper.make_node("Relu", ["edges"], ["features"]),
        helper.make_node("Conv", ["features", "conv1", "bias1"], ["logits"], kernel_shape=[1, 1]),
        helper.make_node("Sigmoid", ["logits"], ["score"]),
        helper.make_node("Gather", ["search", "blue_index"], ["blue"], axis=1),
        helper.make_node("Gather", ["search", "green_index"], ["green"], axis=1),
        helper.make_node("Gather", ["search", "red_index"], ["red"], axis=1),
        helper.make_node("Max", ["blue", "green"], ["other"]),
        helper.make_node("Sub", ["red", "other"], ["red_excess"]),
        helper.make_node("Sub", ["red_excess", "neutral_floor"], ["red_visible"]),
        helper.make_node("Mul", ["red_visible", "color_gain"], ["red_scaled"]),
        helper.make_node("Clip", ["red_scaled", "zero", "one"], ["red_cue"]),
        helper.make_node("Mul", ["score", "red_cue"], ["gated"]),
        helper.make_node("Pad", ["gated", "output_pads"], ["heatmap"], mode="constant"),
    ], "RedDotKeypoint", [helper.make_tensor_value_info("crop", TensorProto.FLOAT, [1, 3, SIDE, SIDE])],
        [helper.make_tensor_value_info("heatmap", TensorProto.FLOAT, [1, 1, SIDE, SIDE])], initializers)
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 13)], ir_version=8)
    onnx.checker.check_model(model)
    onnx.save_model(model, path)


def evaluate(model, positives, negatives):
    return ([(*model.measure(crop), dx, dy) for crop, (dx, dy) in positives],
            [model.measure(crop)[2] for crop in negatives])


def choose_threshold(positive_results, negative_scores):
    scores = np.array([r[2] for r in positive_results])
    aligned = np.array([np.hypot(r[0]-r[3], r[1]-r[4]) <= 2 for r in positive_results])
    negatives = np.array(negative_scores)
    acceptable = [threshold for threshold in np.linspace(.01, .99, 99)
                  if np.all(negatives < threshold) and np.mean((scores >= threshold) & aligned) >= .95]
    if not acceptable:
        raise ValueError("Validation could not separate the red dot from negative frames")
    return round(float(np.median(acceptable)), 3)


def summarize(positive_results, negative_scores, threshold):
    hits = [r for r in positive_results if r[2] >= threshold]
    errors = np.array([np.hypot(r[0]-r[3], r[1]-r[4]) for r in hits])
    return {
        "positive_frames": len(positive_results),
        "detected": len(hits),
        "within_two_px": int(np.count_nonzero(errors <= 2)),
        "position_error_px_p50": round(float(np.median(errors)), 3) if len(errors) else None,
        "position_error_px_p95": round(float(np.percentile(errors, 95)), 3) if len(errors) else None,
        "position_error_px_max": round(float(np.max(errors)), 3) if len(errors) else None,
        "negative_frames": len(negative_scores),
        "false_detections": sum(score >= threshold for score in negative_scores),
    }


def frame_range(text):
    start, end = (int(x) for x in text.split(":"))
    if not 0 <= start < end:
        raise ValueError("Expected an increasing start:end frame range")
    return range(start, end)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--video", required=True, type=Path)
    parser.add_argument("--labels", required=True, type=Path)
    parser.add_argument("--validation", required=True, type=frame_range)
    parser.add_argument("--test", required=True, action="append", type=frame_range)
    parser.add_argument("--negative-train", required=True, type=Path)
    parser.add_argument("--negative-test", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--epochs", default=64, type=int)
    parser.add_argument("--pc-wire", action="store_true", help="Train for the 932-to-416 PC stream")
    args = parser.parse_args()
    cv2.setNumThreads(1)
    output = args.output
    output.parent.mkdir(parents=True, exist_ok=True)
    truth = load_labels(args.labels)
    test_frames = {i for block in args.test for i in block}
    if test_frames.intersection(args.validation):
        raise ValueError("Validation and test frames must be disjoint")

    train_positive, val_positive, test_positive, source_negative = [], [], [], []
    first, last = min(truth), max(truth)
    wire_geometry = (932, 416) if args.pc_wire else None
    label_scale = wire_geometry[1] / wire_geometry[0] if wire_geometry else 1
    for index, _, crop in video_crops(args.video, wire_geometry):
        if index in truth:
            target = test_positive if index in test_frames else val_positive if index in args.validation else train_positive
            label = tuple((offset + .5) * label_scale - .5 for offset in truth[index])
            target.append((crop.copy(), label))
        elif index < first - 6 or index > last + 5:
            source_negative.append(crop.copy())
    if not all((train_positive, val_positive, test_positive, source_negative)):
        raise ValueError("Need training, validation, test, and red-dot-free source frames")

    training_negatives = negative_crops(args.negative_train, wire_geometry)
    test_negatives = negative_crops(args.negative_test, wire_geometry)
    split = len(training_negatives) * 3 // 4
    rng = np.random.default_rng(SEED)
    examples = training_examples(train_positive, training_negatives[:split], rng)
    started = time.perf_counter()
    export_model(output, train(examples, args.epochs, rng))
    model = ReticleModel(output, threshold=.5)
    validation, val_scores = evaluate(model, val_positive, training_negatives[split:])
    threshold = choose_threshold(validation, val_scores)
    results, scores = evaluate(model, test_positive, [*source_negative, *test_negatives])

    output.with_suffix(".json").write_text(json.dumps({
        "crop_size": SIDE, "input_color": "BGR", "input_range": [0, 1],
        "threshold": threshold, "coordinates": "input pixels relative to the center, right/down positive",
        "lens": "red-dot sight shown in training footage",
        "pc_wire_geometry": wire_geometry,
    }, indent=2), encoding="utf-8")
    report = {
        "training_positive_frames": len(train_positive), "training_negative_frames": split,
        "patch_examples": len(examples[0]), "epochs": args.epochs, "training_seconds": round(time.perf_counter()-started, 2),
        "threshold": threshold, "validation": summarize(validation, val_scores, threshold),
        "holdout": summarize(results, scores, threshold),
        "holdout_negative_by_source": {
            "supplied_clip_transitions": summarize([], scores[:len(source_negative)], threshold),
            "separate_capture": summarize([], scores[len(source_negative):], threshold),
        },
    }
    output.with_name(output.stem + "-evaluation.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
