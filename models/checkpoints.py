"""Provision verified third-party models into ignored local storage."""

import argparse
import hashlib
import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.request import urlopen

from .config_loader import load_config

ROOT = Path(__file__).resolve().parents[1]
CHECKPOINTS_DIR = ROOT / "instance" / "checkpoints"
ZOO_COMMIT = "48b10fa505aeb51fbd127fc60a5c660040e823b7"
ZOO_BASE = f"https://media.githubusercontent.com/media/opencv/opencv_zoo/{ZOO_COMMIT}/models"


@dataclass(frozen=True)
class Checkpoint:
    name: str
    url: str
    digest: str
    size: int

    @property
    def destination(self):
        return CHECKPOINTS_DIR / self.name


POSE_CHECKPOINT = Checkpoint(
    "yolo26n-pose.pt",
    "https://github.com/ultralytics/assets/releases/download/v8.4.0/yolo26n-pose.pt",
    "eb3bb8268828aeaf515cec23a4bfafd793944a86fe9af94ba7823609c14522a9",
    7_878_574,
)
FACE_CHECKPOINTS = (
    Checkpoint("face_detection_yunet_2026may.onnx",
               f"{ZOO_BASE}/face_detection_yunet/face_detection_yunet_2026may.onnx",
               "ebafce4e3c118d6554634be5c27ab333b4c047a9a8c3faf1d7cf93101c22f0f0", 229_738),
    Checkpoint("face_recognition_sface_2021dec.onnx",
               f"{ZOO_BASE}/face_recognition_sface/face_recognition_sface_2021dec.onnx",
               "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79", 38_696_353),
)


def provision(checkpoint):
    target = checkpoint.destination
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file() and target.stat().st_size == checkpoint.size:
        with target.open("rb") as existing:
            if hashlib.file_digest(existing, "sha256").hexdigest() == checkpoint.digest:
                return target

    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        download = Path(folder) / checkpoint.name
        digest = hashlib.sha256()
        remaining = checkpoint.size
        with urlopen(checkpoint.url, timeout=30) as response, download.open("wb") as file:
            while chunk := response.read(min(remaining + 1, 1024 * 1024)):
                remaining -= len(chunk)
                if remaining < 0:
                    raise ValueError(f"{checkpoint.name} exceeds the official release size.")
                digest.update(chunk)
                file.write(chunk)
        if remaining or digest.hexdigest() != checkpoint.digest:
            raise ValueError(f"{checkpoint.name} does not match the official release checksum.")
        download.replace(target)
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("feature", nargs="?", default="pose", choices=("pose", "face"))
    args = parser.parse_args()
    if args.feature == "pose":
        config = load_config()
        if (ROOT / config["pose_model"]).resolve() != POSE_CHECKPOINT.destination:
            raise SystemExit("The configured pose model is custom. Install its checkpoint directly.")
        checkpoints = (POSE_CHECKPOINT,)
    else:
        checkpoints = FACE_CHECKPOINTS
    for checkpoint in checkpoints:
        print(provision(checkpoint))


if __name__ == "__main__":
    main()
