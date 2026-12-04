"""Load local detector checkpoints and return labeled frame detections."""

import os
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from threading import Lock

from .config_loader import load_config

ROOT = Path(__file__).resolve().parents[1]


def load_yolo(checkpoint, task):
    settings_dir = Path(os.getenv("YOLO_CONFIG_DIR", ROOT / "instance" / "ultralytics"))
    settings_dir.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("YOLO_CONFIG_DIR", str(settings_dir.resolve()))
    from ultralytics import YOLO

    path = ROOT / checkpoint
    if not path.is_file():
        raise FileNotFoundError(path)
    return YOLO(str(path), task=task)


@dataclass(frozen=True)
class Detection:
    box: tuple[int, int, int, int]
    label: str
    confidence: float


class YoloDetector:
    def __init__(self, kind, config):
        path = ROOT / config[f"{kind}_model"]
        self.model = load_yolo(path, "detect")
        self.confidence = config[f"{kind}_confidence"]
        self.image_size = config.get("image_size", 640)
        self.device = config.get("device", "cpu")
        self.names = self.model.names
        labels = {name.casefold() for name in config[f"{kind}_classes"]}
        self.classes = [index for index, name in self.names.items() if name.casefold() in labels]
        if len(self.classes) != len(labels):
            available = ", ".join(self.names.values())
            raise ValueError(f"{kind} class names do not match {path.name}. Available: {available}")
        self.lock = Lock()

    def predict(self, frame):
        # Ultralytics keeps mutable predictor state on each model instance.
        with self.lock:
            result = self.model.predict(frame, classes=self.classes, conf=self.confidence,
                                        imgsz=self.image_size, device=self.device, verbose=False)[0]
            rows = result.boxes.data.cpu().tolist() if result.boxes is not None else []
        return [Detection(tuple(map(int, coordinates)), self.names[int(class_id)], float(score))
                for *coordinates, score, class_id in rows]


@cache
def get_detector(kind):
    return YoloDetector(kind, load_config())
