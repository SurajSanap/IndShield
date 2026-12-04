"""Application guidance with an optional Gemini connection."""

import re
from collections import OrderedDict, deque
from threading import Lock
from time import monotonic

import requests

DEFAULT_MODEL = "gemini-3.8-flash"
MODEL_NAME = re.compile(r"[a-z0-9][a-z0-9.-]{0,79}")
INSTRUCTIONS = (
    "You explain how to use IndShield, an industrial safety monitoring app. "
    "IndShield has camera setup, fire/PPE/restricted zone detectors, a hands-raised emergency pose, "
    "incident analytics, workplace reports, and MP4 motion amplification. "
    "Provide short, practical instructions and avoid inventing any events or account data. "
    "For imminent danger, tell the user to follow their workplace emergency procedures."
)
GUIDE = (
    ({"camera", "cameras", "webcam", "stream", "feed"}, "Open Cameras and enter a server webcam index such as 0, or a network camera name configured by your administrator. Save it, then open Overview and select Start feed."),
    ({"pose", "gesture", "hands", "emergency"}, "Enable Emergency pose for the camera once its checkpoint is installed. Raise both hands above your shoulders for five seconds in view of the camera. Confirmed events appear under Incidents."),
    ({"fire", "smoke", "alerts", "incident", "incidents"}, "Enable Fire detection on the camera, then start its feed from Overview. Confirmed events appear in Incidents with a camera snapshot."),
    ({"gear", "ppe", "helmet", "hardhat", "vest"}, "Enable PPE on a camera from Cameras. The camera feed labels detected equipment and missing equipment. Confirmed missing-equipment events appear in Incidents."),
    ({"restricted", "zone", "zones"}, "Enable Restricted zone in Cameras. The whole frame is checked by default. Your administrator can define a camera-specific polygon in config.yaml."),
    ({"video", "motion", "amplify", "equipment"}, "Open Motion analysis, upload an MP4, and select Process video. Download the resulting AVI to inspect amplified movement."),
    ({"report", "reports", "complaint"}, "Open Reports and copy the public report link to share with your organization. New submissions appear in Reports."),
    ({"analytics", "chart", "trends"}, "Open Analytics to review the last seven days of recorded incidents, grouped by day and detection type."),
)
DESKTOP_GUIDE = (
    ({"camera", "cameras", "webcam", "stream", "feed"},
     "Open Cameras and enter a webcam index such as 0, a full local stream URL, or an IP Webcam address. "
     "Select Test camera and Save camera. Use Overview to watch or switch feeds."),
    ({"pose", "gesture", "hands", "emergency"},
     "Enable Emergency pose in the camera's safety checks and open the live feed. "
     "Raise both hands above your shoulders for five seconds. Confirmed events appear in Incidents."),
    ({"report", "reports", "complaint"},
     "Open Reports and select New report. Enter the details, attach a file if needed, and submit. "
     "Your report is saved on this PC."),
)


def local_answer(message, *, desktop=False):
    keywords = set(re.findall(r"[a-z]+", message.casefold()))
    guide = DESKTOP_GUIDE + GUIDE if desktop else GUIDE
    score, answer = max(((len(keywords & words), text) for words, text in guide), key=lambda item: item[0])
    if not score:
        return "Ask about cameras, motion analysis, fire or PPE alerts, restricted zones, reports, or incident analytics."
    return answer


def gemini_answer(api_key, model, message, history, *, desktop=False):
    if not MODEL_NAME.fullmatch(model):
        raise ValueError("Invalid Gemini model name.")
    instructions = INSTRUCTIONS
    if desktop:
        instructions += (" This is the Windows desktop app. Cameras accepts a webcam index, a local stream URL, "
                         "or an IP Webcam address. Reports are filed locally under Reports > New report.")
    response = requests.post(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
        json={
            "systemInstruction": {"parts": [{"text": instructions}]},
            "contents": [*history, {"role": "user", "parts": [{"text": message}]}],
            "generationConfig": {"maxOutputTokens": 800},
        },
        timeout=(3, 15),
        allow_redirects=False,
    )
    response.raise_for_status()
    candidates = response.json().get("candidates", [])
    parts = candidates[0].get("content", {}).get("parts", []) if candidates else []
    return "\n".join(part["text"] for part in parts if part.get("text") and not part.get("thought")).strip()


class AssistantLimiter:
    def __init__(self):
        self.recent = OrderedDict()
        self.lock = Lock()

    def allow(self, user_id):
        now = monotonic()
        with self.lock:
            visits = self.recent.setdefault(user_id, deque())
            self.recent.move_to_end(user_id)
            if len(self.recent) > 4096:
                self.recent.popitem(last=False)
            while visits and now - visits[0] >= 60:
                visits.popleft()
            if len(visits) >= 12 or (visits and now - visits[-1] < 2):
                return False
            visits.append(now)
            return True
