"""Start the local Windows app and manage its lifetime."""

import argparse
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import secrets
import threading


def create_mutex(name):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.CreateMutexW(None, False, name)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    return kernel, handle, ctypes.get_last_error() == 183


@contextmanager
def local_service(data_dir):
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
    # Allow Waitress to detect a disconnected client during a long-lived camera response.
    server = create_server(app, host="127.0.0.1", port=0, threads=8, channel_request_lookahead=1)
    address = f"http://127.0.0.1:{server.effective_port}/"
    address_file = data_dir / "runtime-url.txt"
    try:
        address_file.write_text(address, encoding="ascii")
        logging.info("IndShield started at %s", address)
        yield server, address
    finally:
        server.task_dispatcher.shutdown(timeout=2)
        server.close()
        address_file.unlink(missing_ok=True)


def open_window(data_dir):
    import webview

    splash = (Path(__file__).resolve().parent / "templates" / "desktop_startup.html").read_text(encoding="utf-8")
    webview.settings["ALLOW_DOWNLOADS"] = True
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = False
    window = webview.create_window(
        "IndShield", html=splash, width=1240, height=800, min_size=(680, 460),
        background_color="#0e1817",
    )
    closed = threading.Event()
    splash_loaded = threading.Event()
    window.events.loaded += splash_loaded.set

    def wait_for_window():
        loaded = splash_loaded.wait(20)
        if closed.is_set():
            return False
        if not loaded or webview.renderer != "edgechromium":
            ctypes.windll.user32.MessageBoxW(
                None, "IndShield needs the Microsoft Edge WebView2 Runtime. Run IndShield Setup to repair it.",
                "IndShield", 0x10,
            )
            if not closed.is_set():
                window.destroy()
            return False
        return True

    def start_service():
        try:
            with local_service(data_dir) as (server, address):
                if not wait_for_window() or closed.wait(.65):
                    return
                threading.Thread(target=server.run, name="indshield-http", daemon=True).start()
                window.load_url(address)
                closed.wait()
        except Exception:
            logging.exception("IndShield could not start its local workspace.")
            if wait_for_window():
                window.load_html(splash.replace("<body>", '<body class="failed">'))

    worker = threading.Thread(target=start_service, name="indshield-startup")
    worker.start()
    try:
        webview.start(gui="edgechromium", private_mode=False, storage_path=str(data_dir / "webview"))
    finally:
        closed.set()
        splash_loaded.set()
        worker.join()


def run(data_dir, headless=False):
    if headless:
        with local_service(data_dir) as (server, _):
            server.run()
    else:
        open_window(data_dir)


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
