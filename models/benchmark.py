"""Compare local YOLO checkpoints on the same clip and optional labeled split."""

import argparse
import json
from pathlib import Path
from time import perf_counter

import cv2
import numpy as np

from .config_loader import load_config
from .detection import YoloDetector


def read_frames(source, limit):
    capture = cv2.VideoCapture(str(source))
    try:
        frames = []
        for _ in range(limit):
            readable, frame = capture.read()
            if not readable:
                break
            frames.append(frame)
        if not frames:
            raise ValueError(f"No frames could be read from {source}")
        return frames
    finally:
        capture.release()


def benchmark(detector, frames):
    detector.predict(frames[0])
    elapsed = []
    detections = 0
    for frame in frames:
        started = perf_counter()
        detections += len(detector.predict(frame))
        elapsed.append((perf_counter() - started) * 1000)
    return {
        "frames": len(frames), "detections": detections,
        "median_ms": round(float(np.median(elapsed)), 1),
        "p95_ms": round(float(np.percentile(elapsed, 95)), 1),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=("people", "fire", "gear"))
    parser.add_argument("video", type=Path)
    parser.add_argument("--weights", nargs="+", type=Path, help="Local checkpoints to compare")
    parser.add_argument("--frames", default=40, type=int)
    parser.add_argument("--data", type=Path, help="Optional YOLO dataset YAML for accuracy metrics")
    parser.add_argument("--split", default="test", choices=("test", "val"))
    args = parser.parse_args()
    if not 1 <= args.frames <= 120:
        parser.error("--frames must be between 1 and 120")

    config = load_config()
    frames = read_frames(args.video, args.frames)
    weights = args.weights or [config[f"{args.kind}_model"]]
    for weight in weights:
        detector = YoloDetector(args.kind, {**config, f"{args.kind}_model": weight})
        report = {"weights": str(weight), "device": detector.device, **benchmark(detector, frames)}
        if args.data:
            metrics = detector.model.val(data=str(args.data.resolve()), split=args.split, device=detector.device,
                                         imgsz=detector.image_size, classes=detector.classes,
                                         plots=False, verbose=False)
            report["accuracy"] = {
                "map50": round(float(metrics.box.map50), 4),
                "map50_95": round(float(metrics.box.map), 4),
                "per_class": {detector.names[int(class_id)]: {
                    "precision": round(float(metrics.box.p[index]), 4),
                    "recall": round(float(metrics.box.r[index]), 4),
                } for index, class_id in enumerate(metrics.box.ap_class_index)},
            }
        print(json.dumps(report))


if __name__ == "__main__":
    main()
