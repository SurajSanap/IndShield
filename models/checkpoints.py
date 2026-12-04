"""Provision the official pose checkpoint into ignored local storage."""

import hashlib
import tempfile
from pathlib import Path
from urllib.request import urlopen

from .config_loader import load_config

ROOT = Path(__file__).resolve().parents[1]
POSE_FILENAME = "yolo26n-pose.pt"
POSE_URL = f"https://github.com/ultralytics/assets/releases/download/v8.4.0/{POSE_FILENAME}"
POSE_SHA256 = "eb3bb8268828aeaf515cec23a4bfafd793944a86fe9af94ba7823609c14522a9"


def provision_pose():
    target = ROOT / "instance" / "checkpoints" / POSE_FILENAME
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() == POSE_SHA256:
        return target
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        download = Path(folder) / POSE_FILENAME
        with urlopen(POSE_URL, timeout=30) as response:
            data = response.read(16 * 1024 * 1024)
        if hashlib.sha256(data).hexdigest() != POSE_SHA256:
            raise ValueError("The pose checkpoint checksum does not match the official release.")
        download.write_bytes(data)
        download.replace(target)
    return target


if __name__ == "__main__":
    config = load_config()
    if (ROOT / config["pose_model"]).resolve() != ROOT / "instance" / "checkpoints" / POSE_FILENAME:
        raise SystemExit("The configured pose model is custom. Install its checkpoint directly.")
    print(provision_pose())
