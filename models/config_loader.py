import os
from pathlib import Path

import yaml


def load_config(config_path=None):
    default = Path(__file__).resolve().parents[1] / "config.yaml"
    path = config_path or os.getenv("INDSHIELD_MODEL_CONFIG") or default
    with open(path, encoding="utf-8") as file:
        return yaml.safe_load(file)
