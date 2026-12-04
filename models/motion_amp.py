from collections import deque

import cv2
import numpy as np

def process_frame(frame, buffer, alpha, beta):
    avg_intensity = np.mean(buffer, axis=0)
    diff = frame - avg_intensity
    output_frame = beta * frame + alpha * diff
    output_frame = np.clip(output_frame, 0, 255)
    return output_frame.astype(np.uint8)

def amp(in_path, out_path, alpha=2.5, beta=0.7, m=5):
    if m < 1:
        raise ValueError("Motion history must contain at least one frame.")

    capture = cv2.VideoCapture(in_path)
    writer = None
    try:
        readable, frame = capture.read()
        fps = capture.get(cv2.CAP_PROP_FPS)
        if not readable or not np.isfinite(fps) or fps <= 0:
            raise ValueError("The input could not be decoded as a video.")

        height, width = frame.shape[:2]
        if width > 4096 or height > 2160:
            raise ValueError("Choose a video no larger than 4096 × 2160.")

        writer = cv2.VideoWriter(out_path, cv2.VideoWriter_fourcc(*"XVID"), fps, (width, height))
        if not writer.isOpened():
            raise OSError("Could not open the AVI encoder.")

        history = deque(maxlen=m)
        while readable:
            sample = frame.astype(np.float32)
            writer.write(process_frame(sample, history, alpha, beta) if len(history) == m else frame)
            history.append(sample)
            readable, frame = capture.read()
    finally:
        if writer is not None:
            writer.release()
        capture.release()
