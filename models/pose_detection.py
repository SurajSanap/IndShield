"""Recognize a sustained emergency pose independently in each camera stream."""

from functools import cache
from threading import Lock
from time import monotonic

from .detection import Detection, load_yolo


class PosePredictor:
    def __init__(self, config):
        self.model = load_yolo(config["pose_model"], "pose")
        self.confidence = config["pose_confidence"]
        self.device = config.get("device", "cpu")
        self.image_size = config.get("image_size", 640)
        self.lock = Lock()

    def raised_hands(self, frame):
        with self.lock:
            result = self.model.predict(frame, conf=self.confidence, imgsz=self.image_size,
                                        device=self.device, verbose=False)[0]
            if result.keypoints is None or result.keypoints.conf is None:
                return []
            boxes = result.boxes.data.cpu().tolist()
            landmarks = result.keypoints.data.cpu().tolist()

        candidates = []
        for (*coordinates, score, _), points in zip(boxes, landmarks):
            left_shoulder, right_shoulder, left_wrist, right_wrist = (points[i] for i in (5, 6, 9, 10))
            if (min(point[2] for point in (left_shoulder, right_shoulder, left_wrist, right_wrist)) >= self.confidence
                    and left_wrist[1] < left_shoulder[1] and right_wrist[1] < right_shoulder[1]):
                candidates.append(Detection(tuple(map(int, coordinates)), "Hands raised", score))
        return candidates


@cache
def get_pose_predictor(checkpoint, confidence, device, image_size):
    return PosePredictor({"pose_model": checkpoint, "pose_confidence": confidence,
                          "device": device, "image_size": image_size})


def overlaps(first, second):
    width = max(0, min(first[2], second[2]) - max(first[0], second[0]))
    height = max(0, min(first[3], second[3]) - max(first[1], second[1]))
    area = (first[2] - first[0]) * (first[3] - first[1])
    return area > 0 and width * height >= area * 0.3


class PoseEmergencyDetector:
    def __init__(self, predictor, hold_seconds=5):
        self.predictor = predictor
        self.hold_seconds = hold_seconds
        self.box = None
        self.started = None
        self.triggered = False

    def process(self, frame):
        candidates = self.predictor.raised_hands(frame)
        if not candidates:
            self.box = self.started = None
            self.triggered = False
            return None, False

        now = monotonic()
        matches = [item for item in candidates if self.box and overlaps(item.box, self.box)]
        best = max(matches or candidates, key=lambda item: item.confidence)
        if not matches:
            self.started = now
            self.triggered = False
        self.box = best.box
        if not self.triggered and now - self.started >= self.hold_seconds:
            self.triggered = True
            return best, True
        return best, False
