"""Parse and check camera sources for the Windows desktop app."""

from ipaddress import IPv4Address, IPv4Network
import re
from urllib.parse import urlsplit

LAN_NETWORKS = tuple(IPv4Network(prefix) for prefix in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8",
))


def parse_source(value):
    if value.isascii() and value.isdecimal() and len(value) <= 2:
        return int(value)
    shortcut = re.fullmatch(r"([0-9]{1,3}(?:\.[0-9]{1,3}){3})(?::([0-9]{1,5}))?", value)
    if shortcut:
        host, port = shortcut.groups()
        value = f"http://{host}:{int(port or 8080)}/video"
    try:
        if not value or len(value) > 2048 or any(character.isspace() for character in value):
            raise ValueError
        url = urlsplit(value)
        address = IPv4Address(url.hostname)
        if url.port is not None and url.port < 1:
            raise ValueError
        if url.scheme not in {"http", "https", "rtsp"} or url.fragment or url.username is not None:
            raise ValueError
        if not any(address in network for network in LAN_NETWORKS):
            raise ValueError
    except ValueError as error:
        raise ValueError("Enter a webcam index (0–99), a complete local IPv4 address with an optional port, "
                         "or a local HTTP or RTSP camera URL without embedded credentials.") from error
    return value


def read_preview(source):
    import cv2

    from .camera_monitor import open_capture

    try:
        capture = open_capture(source)
        try:
            if capture.isOpened():
                readable, frame = capture.read()
                if readable and frame is not None:
                    height, width = frame.shape[:2]
                    return f"{width} × {height}"
        finally:
            capture.release()
    except (OSError, cv2.error):
        pass
    return None
