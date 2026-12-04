"""Local employee enrollment and recognition with OpenCV YuNet and SFace."""

from io import BytesIO

import cv2
import numpy as np
from PIL import Image, UnidentifiedImageError

from .camera_monitor import draw_box, mjpeg
from .checkpoints import FACE_CHECKPOINTS

EMBEDDING_SIZE = 128
MATCH_THRESHOLD = 0.50
MATCH_MARGIN = 0.05


class FaceEngine:
    def __init__(self):
        detector_path, recognizer_path = (checkpoint.destination for checkpoint in FACE_CHECKPOINTS)
        self.detector = cv2.FaceDetectorYN.create(str(detector_path), "", (320, 320), 0.85)
        self.recognizer = cv2.FaceRecognizerSF.create(str(recognizer_path), "")

    def faces(self, frame):
        height, width = frame.shape[:2]
        self.detector.setInputSize((width, height))
        _, faces = self.detector.detect(frame)
        return [] if faces is None else faces

    def embedding(self, frame, face):
        aligned = self.recognizer.alignCrop(frame, face)
        feature = self.recognizer.feature(aligned).flatten().astype("<f4")
        norm = np.linalg.norm(feature)
        if feature.size != EMBEDDING_SIZE or not np.isfinite(norm) or norm == 0:
            raise ValueError("A face could not be encoded.")
        return feature / norm

    def enroll(self, image):
        try:
            with Image.open(BytesIO(image), formats=["JPEG", "PNG"]) as portrait:
                if max(portrait.size) > 4096:
                    raise ValueError("Choose a portrait up to 4096 pixels on its longest side.")
        except (UnidentifiedImageError, Image.DecompressionBombError, OSError) as error:
            raise ValueError("Choose a readable JPEG or PNG portrait.") from error
        frame = cv2.imdecode(np.frombuffer(image, dtype=np.uint8), cv2.IMREAD_REDUCED_COLOR_2)
        if frame is None:
            raise ValueError("Choose a readable JPEG or PNG portrait.")
        faces = self.faces(frame)
        if len(faces) != 1:
            raise ValueError("Choose a clear photo containing exactly one face.")
        return self.embedding(frame, faces[0]).tobytes()


def best_match(embedding, enrolled):
    if not enrolled:
        return "Unknown"
    scores = sorted(((float(np.dot(embedding, feature)), name) for name, feature in enrolled), reverse=True)
    best, name = scores[0]
    if best < MATCH_THRESHOLD or (len(scores) > 1 and best - scores[1][0] < MATCH_MARGIN):
        return "Unknown"
    return name


def recognition_frames(capture, known, engine):
    enrolled = [(name, np.frombuffer(data, dtype="<f4")) for name, data in known
                if len(data) == EMBEDDING_SIZE * 4]
    try:
        while True:
            readable, frame = capture.read()
            if not readable:
                return
            height, width = frame.shape[:2]
            if width > 960:
                frame = cv2.resize(frame, (960, max(1, round(height * 960 / width))))
            output = frame.copy()
            for face in engine.faces(frame):
                name = best_match(engine.embedding(frame, face), enrolled)
                x, y, width, height = map(int, face[:4])
                draw_box(output, (x, y, x + width, y + height), name, (107, 223, 122))
            encoded, data = cv2.imencode(".jpg", output)
            if encoded:
                yield mjpeg(data.tobytes())
    finally:
        capture.release()
