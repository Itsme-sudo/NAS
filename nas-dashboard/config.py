import os
import threading
import time
from pathlib import Path

HOME = Path.home()
HERE = Path(__file__).resolve().parent
SHARED = Path(os.environ.get("NAS_SHARED", str(HOME / "storage" / "shared")))
WEB = Path(os.environ.get("NAS_WEB", str(HERE / "www")))
UPLOADS = Path(os.environ.get("NAS_UPLOADS", str(SHARED / "uploads")))

HOST = os.environ.get("NAS_HOST", "0.0.0.0")
PORT = int(os.environ.get("NAS_PORT", "8080"))
MAX_UPLOAD = int(os.environ.get("NAS_MAX_UPLOAD_MB", "200")) * 1024 * 1024
MAX_JSON_BODY = 64 * 1024
LIST_LIMIT = 1000
SEARCH_LIMIT = 200
ALLOW_REMOTE_HARDWARE = os.environ.get("NAS_REMOTE_HARDWARE", "0") == "1"

PW_FILE = HOME / ".nas-dashboard" / "password"
MIN_PASSWORD = 10

SHARED_REAL = None
UPLOADS_REAL = None
PROTECTED = []
AUTH_VALUE = b""
START_TIME = time.time()

HW_LOCK = threading.Lock()
TORCH_STATE = "unknown"

SAFE_INLINE = {
    "image/jpeg", "image/png", "image/gif", "image/webp",
    "application/pdf", "text/plain",
}

TERMUX_TOOLS = [
    "termux-battery-status", "termux-camera-info", "termux-camera-photo",
    "termux-microphone-record", "termux-torch", "termux-wifi-connectioninfo",
    "termux-sensor", "termux-volume",
]

APPS = {
    "youtube": ("YouTube", "com.google.android.youtube",
                "com.google.android.youtube.app.honeycomb.Shell$HomeActivity"),
    "chrome": ("Chrome", "com.android.chrome", "com.google.android.apps.chrome.Main"),
    "whatsapp": ("WhatsApp", "com.whatsapp", "com.whatsapp.Main"),
    "settings": ("Settings", "com.android.settings", "com.android.settings.Settings"),
}
