"""Start the local Windows app and manage its lifetime."""

import argparse
import ctypes
from ctypes import wintypes
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import secrets
import threading
import webbrowser


def create_mutex(name):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.CreateMutexW(None, False, name)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    return kernel, handle, ctypes.get_last_error() == 183


def open_window(server, address, data_dir):
    import tkinter as tk
    from tkinter import ttk

    window = tk.Tk()
    window.title("IndShield")
    window.minsize(375, 160)
    panel = ttk.Frame(window, padding=20)
    panel.grid(sticky="nsew")
    ttk.Label(panel, text="IndShield is running", font=("Segoe UI", 16, "bold")).grid(sticky="w")
    ttk.Label(panel, text="Keep this window open while using the dashboard.").grid(sticky="w", pady=(4, 16))
    actions = ttk.Frame(panel)
    actions.grid(sticky="w")
    ttk.Button(actions, text="Open dashboard", command=lambda: webbrowser.open(address)).pack(side="left")
    ttk.Button(actions, text="Exit IndShield", command=window.destroy).pack(side="left", padx=8)
    ttk.Button(actions, text="Data folder", command=lambda: os.startfile(data_dir)).pack(side="left")
    threading.Thread(target=server.run, name="indshield-http", daemon=True).start()
    window.after(250, lambda: webbrowser.open(address))
    window.mainloop()


def run(data_dir, headless=False):
    from waitress import create_server

    data_dir.mkdir(parents=True, exist_ok=True)
    key_path = data_dir / "session-key"
    if not key_path.exists():
        key_path.write_text(secrets.token_hex(32), encoding="ascii")
    os.environ["INDSHIELD_DESKTOP_DATA"] = str(data_dir)
    os.environ["INDSHIELD_DESKTOP_SESSION_KEY"] = key_path.read_text(encoding="ascii").strip()
    os.environ["YOLO_CONFIG_DIR"] = str(data_dir / "ultralytics")

    from app import app, db

    with app.app_context():
        db.create_all()
    server = create_server(app, host="127.0.0.1", port=0, threads=8)
    address = f"http://127.0.0.1:{server.effective_port}/"
    address_file = data_dir / "runtime-url.txt"
    try:
        address_file.write_text(address, encoding="ascii")
        logging.info("IndShield started at %s", address)
        if headless:
            server.run()
        else:
            open_window(server, address, data_dir)
    finally:
        server.close()
        server.task_dispatcher.shutdown(timeout=2)
        address_file.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, help="Use a separate directory for a test instance")
    parser.add_argument("--headless", action="store_true", help="Run a test instance without opening windows")
    args = parser.parse_args()
    data_dir = (args.data_dir or Path(os.environ["LOCALAPPDATA"]) / "IndShield").resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(data_dir / "indshield.log", maxBytes=2_000_000, backupCount=2, encoding="utf-8")
    logging.basicConfig(handlers=[handler], level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    mutex = r"Local\IndShield.Desktop" if args.data_dir is None else fr"Local\IndShield.Test.{data_dir.name}"
    kernel, handle, running = create_mutex(mutex)
    try:
        if running:
            if not args.headless:
                ctypes.windll.user32.MessageBoxW(None, "IndShield is already running. Use the existing IndShield window.",
                                                  "IndShield", 0x40)
            return 1
        run(data_dir, args.headless)
    except Exception:
        logging.exception("IndShield could not start.")
        if not args.headless:
            ctypes.windll.user32.MessageBoxW(None, f"IndShield could not start. See {data_dir / 'indshield.log'}.",
                                              "IndShield", 0x10)
        return 1
    finally:
        kernel.CloseHandle(handle)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
