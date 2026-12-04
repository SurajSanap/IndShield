"""Process camera frames and distinguish current annotations from new incidents."""

import logging

import cv2
import numpy as np

from .config_loader import load_config
from .detection import get_detector
from .pose_detection import PoseEmergencyDetector, get_pose_predictor

LOGGER = logging.getLogger(__name__)
INCIDENTS = {"people": "Restricted zone entry", "fire": "Fire detected", "gear": "Missing safety gear"}
COLORS = {"people": (255, 148, 58), "fire": (39, 58, 244), "risk": (55, 175, 253),
          "gear": (96, 201, 64), "pose": (232, 102, 204)}


def open_capture(source):
    if isinstance(source, str) and "://" in source:
        return cv2.VideoCapture(source, cv2.CAP_FFMPEG, [
            cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 5000, cv2.CAP_PROP_READ_TIMEOUT_MSEC, 8000,
        ])
    return cv2.VideoCapture(source)


def mjpeg(jpeg):
    return b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + jpeg + b"\r\n"


class Confirmation:
    def __init__(self, frames):
        self.frames = frames
        self.count = 0

    def process(self, detected):
        self.count = min(self.count + 1, self.frames + 1) if detected else 0
        return self.count == self.frames


def zone_contour(region, frame):
    if region is None:
        return None
    points = np.asarray(region, dtype=np.float32)
    if (points.ndim != 2 or points.shape[0] < 3 or points.shape[1] != 2
            or not np.isfinite(points).all() or (points < 0).any() or (points > 1).any()):
        raise ValueError("A restricted zone needs three or more normalized [x, y] points.")
    height, width = frame.shape[:2]
    return np.rint(points * [width - 1, height - 1]).astype(np.int32)


def draw_box(frame, box, label, color):
    left, top, right, bottom = box
    cv2.rectangle(frame, (left, top), (right, bottom), color, 2)
    cv2.putText(frame, label, (max(0, left), max(19, top - 7)),
                cv2.FONT_HERSHEY_SIMPLEX, 0.55, color, 2, cv2.LINE_AA)


class CameraMonitor:
    def __init__(self, camera_id, enabled):
        config = load_config() if enabled else {}
        self.detectors = {}
        self.failures = set()
        self.pose = None
        self.region = config.get("people_regions", {}).get(camera_id)
        self.confirmations = {kind: Confirmation(max(1, config.get("confirmation_frames", 3)))
                              for kind in enabled if kind in INCIDENTS}
        for kind in enabled:
            try:
                if kind == "pose":
                    predictor = get_pose_predictor(config["pose_model"], config["pose_confidence"],
                                                   config.get("device", "cpu"), config.get("image_size", 640))
                    self.pose = PoseEmergencyDetector(predictor, config.get("pose_hold_seconds", 5))
                else:
                    self.detectors[kind] = get_detector(kind)
            except Exception:
                LOGGER.exception("Could not load the %s detector", kind)
                self.failures.add(kind)

    def process(self, frame):
        output = frame.copy()
        incidents = []
        for kind, detector in self.detectors.items():
            if kind in self.failures:
                continue
            try:
                detections = detector.predict(frame)
                if kind == "people":
                    contour = zone_contour(self.region, frame)
                    if contour is not None:
                        cv2.polylines(output, [contour], True, COLORS[kind], 2, cv2.LINE_AA)
                        detections = [item for item in detections
                                      if cv2.pointPolygonTest(contour, ((item.box[0] + item.box[2]) / 2,
                                                                      float(item.box[3])), False) >= 0]
                detected = False
                for item in detections:
                    violation = kind != "gear" or item.label.casefold().startswith("no-")
                    detected |= violation
                    label = "Zone entry" if kind == "people" and self.region is not None else item.label
                    color = COLORS["risk"] if kind == "gear" and violation else COLORS[kind]
                    draw_box(output, item.box, f"{label} {item.confidence:.0%}", color)
                if self.confirmations[kind].process(detected):
                    incidents.append(INCIDENTS[kind])
            except Exception:
                LOGGER.exception("The %s detector failed during inference", kind)
                self.failures.add(kind)

        if self.pose is not None and "pose" not in self.failures:
            try:
                pose, triggered = self.pose.process(frame)
                if pose:
                    draw_box(output, pose.box, "Emergency pose" if triggered else pose.label, COLORS["pose"])
                if triggered:
                    incidents.append("Emergency pose detected")
            except Exception:
                LOGGER.exception("The pose detector failed during inference")
                self.failures.add("pose")

        if self.failures:
            names = ", ".join(sorted(self.failures))
            cv2.putText(output, f"Unavailable: {names}", (12, 25), cv2.FONT_HERSHEY_SIMPLEX,
                        0.6, COLORS["risk"], 2, cv2.LINE_AA)
        return output, incidents
