from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, copy_metadata

root = Path(SPECPATH).resolve().parents[1]
from models.checkpoints import FACE_CHECKPOINTS, POSE_CHECKPOINT

data_files = [
    (str(root / "templates"), "templates"),
    (str(root / "static" / "css"), "static/css"),
    (str(root / "static" / "js"), "static/js"),
    (str(root / "static" / "img" / "factory-floor.png"), "static/img"),
    (str(root / "config.yaml"), "."),
    (str(root / "LICENSE..md"), "."),
]
data_files.extend((str(root / "models" / name), "models")
                  for name in ("fire.pt", "gear.pt", "yolov8n.pt"))
data_files.extend((str(checkpoint.destination), "instance/checkpoints")
                  for checkpoint in (*FACE_CHECKPOINTS, POSE_CHECKPOINT))
data_files.extend(collect_data_files("ultralytics"))
data_files.extend(copy_metadata("ultralytics"))
# pywebview reads its JavaScript bridge files at runtime.
data_files.extend(collect_data_files("webview", subdir="js"))

analysis = Analysis(
    [str(root / "desktop.py")],
    pathex=[str(root)],
    # Torchvision loads its Windows operators dynamically, including _C_stable in newer releases.
    binaries=collect_dynamic_libs("torchvision", search_patterns=["*.dll", "*.pyd"]),
    datas=data_files,
    hiddenimports=["webview.platforms.winforms"],
    excludes=["IPython", "jupyter", "pytest", "playwright", "tensorflow"],
)
archive = PYZ(analysis.pure)
exe = EXE(archive, analysis.scripts, [], exclude_binaries=True, name="IndShield", console=False, upx=False,
          icon=str(root / "packaging" / "windows" / "IndShield.ico"))
bundle = COLLECT(exe, analysis.binaries, analysis.datas, name="IndShield", upx=False)
