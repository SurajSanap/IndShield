"""Build a Windows app folder and optionally wrap it in an Inno Setup installer."""

import argparse
import os
from pathlib import Path
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inno-compiler", type=Path, help="Path to ISCC.exe")
    parser.add_argument("--version", default="0.3.0")
    args = parser.parse_args()
    compiler = args.inno_compiler.resolve() if args.inno_compiler else None
    if compiler and not compiler.is_file():
        parser.error(f"Inno Setup compiler not found: {compiler}")

    scripts = Path(__file__).resolve().parent
    root = scripts.parents[1]
    build = root / "build" / "windows"
    dist = root / "dist" / "windows"
    cache_paths = {
        "PYTHONUSERBASE": build / "python-user",
        "YOLO_CONFIG_DIR": build / "ultralytics",
        "MPLCONFIGDIR": build / "matplotlib",
    }
    for path in cache_paths.values():
        path.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "PYTHONNOUSERSITE": "1",
           **{name: str(path) for name, path in cache_paths.items()}}
    for feature in ("pose", "face"):
        subprocess.run([sys.executable, "-m", "models.checkpoints", feature], cwd=root, env=env, check=True)
    subprocess.run(
        [sys.executable, "-m", "PyInstaller", "--noconfirm", "--workpath", str(build),
         "--distpath", str(dist), str(scripts / "indshield.spec")],
        cwd=root, env=env, check=True,
    )
    if compiler:
        subprocess.run(
            [str(compiler), f"/DBundleDir={dist / 'IndShield'}", f"/DOutputFolder={dist}",
             f"/DAppVersion={args.version}", str(scripts / "IndShield.iss")],
            cwd=root, check=True,
        )
        print(dist / "IndShieldSetup.exe")


if __name__ == "__main__":
    main()
