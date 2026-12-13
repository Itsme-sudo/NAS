#!/usr/bin/env python3
"""
Termux Android NAS + Device Control Centre
------------------------------------------
Save as:   ~/storage/shared/nas-dashboard/server.py
Pages in:  ~/storage/shared/nas-dashboard/www/index.html
           ~/storage/shared/nas-dashboard/www/android.html

Run:       python server.py --set-password     (once)
           python server.py                    (start)
           python server.py --local-only       (only this phone can connect)

Dashboard: http://127.0.0.1:8080/        (NAS)
           http://127.0.0.1:8080/android (device control)
"""

import argparse
import base64
import getpass
import hmac
import json
import mimetypes
import os
import platform
import re
import secrets
import shutil
import socket
import stat as statmod
import subprocess
import sys
import threading
import time
import traceback
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

# --------------------------------------------------------------------------
# Configuration (override with environment variables if needed)
# --------------------------------------------------------------------------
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

# Camera / microphone / flashlight from other devices on the network.
# Off by default: only the phone itself may trigger them.
ALLOW_REMOTE_HARDWARE = os.environ.get("NAS_REMOTE_HARDWARE", "0") == "1"

PW_FILE = HOME / ".nas-dashboard" / "password"
MIN_PASSWORD = 10

mimetypes.add_type("audio/mp4", ".m4a")
mimetypes.add_type("audio/aac", ".aac")

SHARED_REAL = None   # resolved at startup
UPLOADS_REAL = None
PROTECTED = []       # paths that can never be deleted
AUTH_VALUE = b""
START_TIME = time.time()

HW_LOCK = threading.Lock()
TORCH_STATE = "unknown"   # Android has no API to read it; last commanded state

SAFE_INLINE = {
    "image/jpeg", "image/png", "image/gif", "image/webp",
    "application/pdf", "text/plain",
}

TERMUX_TOOLS = [
    "termux-battery-status", "termux-camera-info", "termux-camera-photo",
    "termux-microphone-record", "termux-torch", "termux-wifi-connectioninfo",
    "termux-sensor", "termux-volume",
]

# Apps that can be opened or closed: id -> (label, package, launcher activity).
# Add your own here; only apps in this list can be controlled.
APPS = {
    "youtube": ("YouTube", "com.google.android.youtube",
                "com.google.android.youtube.app.honeycomb.Shell$HomeActivity"),
    "chrome": ("Chrome", "com.android.chrome", "com.google.android.apps.chrome.Main"),
    "whatsapp": ("WhatsApp", "com.whatsapp", "com.whatsapp.Main"),
    "settings": ("Settings", "com.android.settings", "com.android.settings.Settings"),
}


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def safe_path(rel):
    """Resolve a user supplied relative path inside shared storage only."""
    rel = (rel or "").replace("\\", "/").strip("/")
    if "\x00" in rel:
        raise ApiError(400, "Invalid path")
    target = (SHARED_REAL / rel).resolve()
    if target != SHARED_REAL and SHARED_REAL not in target.parents:
        raise ApiError(403, "Path is outside shared storage")
    return target


def rel_of(path):
    path = Path(path)
    if path == SHARED_REAL:
        return ""
    return path.relative_to(SHARED_REAL).as_posix()


def clean_filename(name):
    name = os.path.basename((name or "").replace("\\", "/")).strip()
    name = re.sub(r'[\x00-\x1f<>:"|?*]', "_", name)
    name = name.strip(". ")
    if not name:
        raise ApiError(400, "Invalid file name")
    if len(name.encode("utf-8")) > 200:
        raise ApiError(400, "File name too long")
    return name


def unique_path(directory, name):
    target = directory / name
    if not target.exists():
        return target
    stem, suffix = os.path.splitext(name)
    for i in range(1, 1000):
        candidate = directory / "{} ({}){}".format(stem, i, suffix)
        if not candidate.exists():
            return candidate
    raise ApiError(409, "Too many files with the same name")


def timestamp():
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def download_url(rel, inline=False):
    url = "/api/download?path=" + quote(rel)
    return url + "&inline=1" if inline else url


def lan_address():
    try:
        out = subprocess.check_output(
            ["ip", "-o", "-4", "addr", "show"],
            stderr=subprocess.DEVNULL, universal_newlines=True, timeout=3)
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 4 and parts[2] == "inet":
                if parts[1].startswith(("wlan", "ap", "eth", "rndis", "swlan")):
                    return parts[3].split("/")[0], parts[1]
    except Exception:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("192.0.2.1", 9))   # no packet is sent for UDP connect
        ip = s.getsockname()[0]
        s.close()
        return ip, "unknown"
    except Exception:
        return "Unavailable", "Unknown"


# --------------------------------------------------------------------------
# Termux:API wrapper (fixed argument lists only, never a shell)
# --------------------------------------------------------------------------
def run_termux(cmd, timeout=15, parse_json=True):
    try:
        p = subprocess.run(
            cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, universal_newlines=True, timeout=timeout)
    except FileNotFoundError:
        raise ApiError(501, "{} not found. Run: pkg install termux-api".format(cmd[0]))
    except subprocess.TimeoutExpired:
        raise ApiError(504, "{} timed out. Install the separate Termux:API Android app "
                            "and grant the needed permission.".format(cmd[0]))
    out = (p.stdout or "").strip()
    err = (p.stderr or "").strip()
    if p.returncode != 0:
        raise ApiError(502, "{} failed: {}".format(cmd[0], err or out or "exit code %d" % p.returncode))
    if not parse_json:
        return out
    if not out:
        return {}
    try:
        return json.loads(out)
    except ValueError:
        return {"raw": out}


def api_capture(camera):
    if not re.fullmatch(r"\d", camera or ""):
        raise ApiError(400, "Invalid camera id")
    if not HW_LOCK.acquire(False):
        raise ApiError(409, "Another camera or microphone action is running")
    try:
        UPLOADS_REAL.mkdir(parents=True, exist_ok=True)
        target = UPLOADS_REAL / "photo_{}_cam{}.jpg".format(timestamp(), camera)
        run_termux(["termux-camera-photo", "-c", camera, str(target)],
                   timeout=40, parse_json=False)
        if not target.is_file() or target.stat().st_size == 0:
            raise ApiError(500, "Camera command finished but no photo was created. "
                                "Check the camera permission for Termux:API.")
        rel = rel_of(target)
        return {"success": True, "filename": target.name, "path": rel,
                "size": target.stat().st_size,
                "url": download_url(rel, True), "download": download_url(rel)}
    finally:
        HW_LOCK.release()


def mic_is_recording():
    info = run_termux(["termux-microphone-record", "-i"], timeout=8)
    return bool(isinstance(info, dict) and info.get("isRecording"))


def api_record(seconds):
    if seconds not in (5, 10, 20, 30, 60):
        raise ApiError(400, "Duration must be 5, 10, 20, 30 or 60 seconds")
    if not HW_LOCK.acquire(False):
        raise ApiError(409, "Another camera or microphone action is running")
    try:
        if mic_is_recording():
            raise ApiError(409, "The microphone is already recording")
        UPLOADS_REAL.mkdir(parents=True, exist_ok=True)
        target = UPLOADS_REAL / "recording_{}.m4a".format(timestamp())
        run_termux(["termux-microphone-record", "-f", str(target),
                    "-l", str(seconds), "-e", "aac"], timeout=12, parse_json=False)
        started = time.time()
        # The command returns immediately; wait until Android stops recording.
        while True:
            time.sleep(1)
            elapsed = time.time() - started
            try:
                recording = mic_is_recording()
            except ApiError:
                recording = elapsed < seconds
            if elapsed >= 1.5 and not recording:
                break
            if elapsed > seconds + 5:
                try:
                    run_termux(["termux-microphone-record", "-q"], timeout=8, parse_json=False)
                except ApiError:
                    pass
                break
        time.sleep(0.5)
        if not target.is_file() or target.stat().st_size == 0:
            raise ApiError(500, "Recording finished but no audio file was created. "
                                "Check the microphone permission for Termux:API.")
        rel = rel_of(target)
        return {"success": True, "filename": target.name, "path": rel,
                "size": target.stat().st_size, "seconds": seconds,
                "url": download_url(rel, True), "download": download_url(rel)}
    finally:
        HW_LOCK.release()


def api_record_stop():
    run_termux(["termux-microphone-record", "-q"], timeout=8, parse_json=False)
    return {"success": True, "message": "Stop requested"}


def api_torch(state):
    global TORCH_STATE
    if state not in ("on", "off"):
        raise ApiError(400, "State must be 'on' or 'off'")
    run_termux(["termux-torch", state], timeout=10, parse_json=False)
    TORCH_STATE = state
    return {"success": True, "state": state}


def api_sensors(read_name):
    listing = run_termux(["termux-sensor", "-l"], timeout=12)
    names = listing.get("sensors", []) if isinstance(listing, dict) else []
    if not read_name:
        return {"success": True, "data": {"sensors": names}}
    if read_name not in names:
        raise ApiError(400, "Unknown sensor")
    reading = run_termux(["termux-sensor", "-s", read_name, "-n", "1"], timeout=15)
    return {"success": True, "data": reading}


def api_app(app_id, action):
    if app_id not in APPS:
        raise ApiError(400, "Unknown app")
    label, package, activity = APPS[app_id]
    if action == "start":
        cmd = ["am", "start", "-n", "{}/{}".format(package, activity)]
    elif action == "stop":
        stop = "am force-stop " + package   # package comes from APPS only
        if shutil.which("su"):
            cmd = ["su", "-c", stop]
        elif shutil.which("adb"):
            cmd = ["adb", "shell", stop]
        else:
            raise ApiError(501, "Closing apps needs root, or ADB: pkg install android-tools "
                                "and pair it with Wireless debugging.")
    else:
        raise ApiError(400, "Action must be 'start' or 'stop'")
    try:
        p = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, universal_newlines=True, timeout=15)
    except FileNotFoundError:
        raise ApiError(501, "{} not found".format(cmd[0]))
    except subprocess.TimeoutExpired:
        raise ApiError(504, "The command timed out")
    out = (p.stdout or "").strip()
    # "am" can exit with 0 even when it failed, so check its text too
    if p.returncode != 0 or re.search(r"^(Error|Exception)|SecurityException", out, re.M):
        raise ApiError(502, out[-300:] or "Command failed")
    return {"success": True, "app": label, "action": action}


def api_tools():
    return {"success": True,
            "data": {t: shutil.which(t) is not None for t in TERMUX_TOOLS}}


# --------------------------------------------------------------------------
# System status
# --------------------------------------------------------------------------
_cpu_prev = None
_cpu_lock = threading.Lock()


def read_cpu():
    global _cpu_prev
    try:
        with open("/proc/stat") as f:
            vals = [int(x) for x in f.readline().split()[1:]]
    except Exception:
        return None   # Android 8+ often blocks /proc/stat
    idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
    total = sum(vals)
    with _cpu_lock:
        prev = _cpu_prev
        _cpu_prev = (total, idle)
    if not prev:
        return 0.0
    dt, di = total - prev[0], idle - prev[1]
    if dt <= 0:
        return 0.0
    return round(max(0.0, min(100.0, 100.0 * (dt - di) / dt)), 1)


def read_memory():
    try:
        data = {}
        with open("/proc/meminfo") as f:
            for line in f:
                parts = line.split()
                if len(parts) >= 2:
                    data[parts[0].rstrip(":")] = int(parts[1]) * 1024
        total = data.get("MemTotal", 0)
        avail = data.get("MemAvailable", data.get("MemFree", 0))
        used = max(0, total - avail)
        return {"total": total, "used": used, "free": avail,
                "percent": round(used * 100.0 / total, 1) if total else 0}
    except Exception:
        return {}


def read_uptime():
    try:
        with open("/proc/uptime") as f:
            s = int(float(f.read().split()[0]))
    except Exception:
        s = int(time.time() - START_TIME)
        return "{}d {}h {}m (server)".format(s // 86400, s % 86400 // 3600, s % 3600 // 60)
    return "{}d {}h {}m".format(s // 86400, s % 86400 // 3600, s % 3600 // 60)


def port_status():
    ports = {"SSH": 8022, "HTTP (this server)": PORT, "SMB": 445, "FTP": 2121}
    result = {}
    for name, port in ports.items():
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(0.4)
        try:
            s.connect(("127.0.0.1", port))
            result[name] = {"port": port, "status": "ONLINE"}
        except Exception:
            result[name] = {"port": port, "status": "OFFLINE"}
        finally:
            s.close()
    return result


def storage_status():
    result = {}
    for name, path in (("Internal storage", SHARED_REAL), ("Termux home", HOME)):
        try:
            u = shutil.disk_usage(str(path))
            result[name] = {"total": u.total, "used": u.used, "free": u.free,
                            "percent": round(u.used * 100.0 / u.total, 1) if u.total else 0}
        except Exception:
            result[name] = {"error": "Unavailable"}
    return result


def system_status(is_local):
    ip, iface = lan_address()
    try:
        load = round(os.getloadavg()[0], 2)
    except Exception:
        load = None
    return {
        "success": True,
        "cpu": read_cpu(),
        "load": load,
        "memory": read_memory(),
        "storage": storage_status(),
        "network": {"hostname": socket.gethostname(), "ip": ip, "interface": iface},
        "services": port_status(),
        "uptime": read_uptime(),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "port": PORT,
        "max_upload": MAX_UPLOAD,
        "uploads_path": rel_of(UPLOADS_REAL),
        "is_local": is_local,
        "hardware_allowed": is_local or ALLOW_REMOTE_HARDWARE,
    }


# --------------------------------------------------------------------------
# File operations
# --------------------------------------------------------------------------
def api_files(rel):
    d = safe_path(rel)
    if not d.is_dir():
        raise ApiError(400, "Not a directory")
    try:
        entries = list(d.iterdir())
    except PermissionError:
        raise ApiError(403, "Permission denied")
    entries.sort(key=lambda p: (not p.is_dir(), p.name.lower()))
    items = []
    for p in entries[:LIST_LIMIT]:
        try:
            st = p.stat()
        except OSError:
            continue
        is_dir = statmod.S_ISDIR(st.st_mode)
        items.append({"name": p.name, "directory": is_dir,
                      "size": 0 if is_dir else st.st_size,
                      "modified": int(st.st_mtime)})
    return {"success": True, "path": rel_of(d),
            "parent": None if d == SHARED_REAL else rel_of(d.parent),
            "files": items, "total": len(entries),
            "truncated": len(entries) > LIST_LIMIT}


def api_search(query, rel):
    query = (query or "").strip().lower()
    if len(query) < 2:
        raise ApiError(400, "Search text must have at least 2 characters")
    root = safe_path(rel)
    if not root.is_dir():
        raise ApiError(400, "Not a directory")
    results, truncated = [], False
    deadline = time.time() + 6
    for dirpath, dirnames, filenames in os.walk(str(root)):
        if time.time() > deadline:
            truncated = True
            break
        for name in dirnames + filenames:
            if query in name.lower():
                full = Path(dirpath) / name
                try:
                    st = full.stat()
                except OSError:
                    continue
                is_dir = statmod.S_ISDIR(st.st_mode)
                results.append({"name": name, "path": rel_of(full), "directory": is_dir,
                                "size": 0 if is_dir else st.st_size,
                                "modified": int(st.st_mtime)})
                if len(results) >= SEARCH_LIMIT:
                    truncated = True
                    break
        if truncated:
            break
    return {"success": True, "query": query, "results": results, "truncated": truncated}


def api_mkdir(rel, name):
    parent = safe_path(rel)
    if not parent.is_dir():
        raise ApiError(400, "Parent is not a directory")
    target = parent / clean_filename(name)
    if target.exists():
        raise ApiError(409, "A file or folder with that name already exists")
    target.mkdir()
    return {"success": True, "path": rel_of(target)}


def api_delete(rel, recursive):
    target = safe_path(rel)
    if not (target.exists() or target.is_symlink()):
        raise ApiError(404, "Not found")
    for p in PROTECTED:
        if target == p or target in p.parents:
            raise ApiError(403, "This path is protected and cannot be deleted")
    if target.is_dir():
        if recursive:
            shutil.rmtree(str(target))
        else:
            try:
                target.rmdir()
            except OSError:
                raise ApiError(409, "Folder is not empty")
    else:
        target.unlink()
    return {"success": True, "deleted": rel}


# --------------------------------------------------------------------------
# HTTP handler
# --------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    server_version = "TermuxNAS/2.0"
    sys_version = ""
    timeout = 120

    def log_message(self, fmt, *args):
        sys.stderr.write("[NAS] {} {}\n".format(self.client_address[0], fmt % args))

    # ---- security helpers ----
    def is_local(self):
        client = self.client_address[0]
        if client in ("127.0.0.1", "::1"):
            return True
        try:
            return client == self.connection.getsockname()[0]   # phone's own LAN IP
        except Exception:
            return False

    def require_hardware(self):
        if not (self.is_local() or ALLOW_REMOTE_HARDWARE):
            raise ApiError(403, "Camera, microphone and flashlight can only be used from "
                                "the phone itself. Start the server with NAS_REMOTE_HARDWARE=1 "
                                "to allow other devices.")

    def authenticate(self):
        header = self.headers.get("Authorization", "")
        if hmac.compare_digest(header.encode("utf-8", "replace"), AUTH_VALUE):
            return True
        if header:
            time.sleep(1)   # slow down password guessing
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="Termux NAS"')
        self.send_header("Content-Length", "0")
        self.end_headers()
        self.close_connection = True
        return False

    def check_origin(self):
        origin = self.headers.get("Origin")
        if origin and origin != "null":
            if urlparse(origin).netloc != self.headers.get("Host", ""):
                raise ApiError(403, "Cross-site request blocked")
        elif origin == "null":
            raise ApiError(403, "Cross-site request blocked")

    # ---- response helpers ----
    def _std_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")

    def send_json(self, data, code=200):
        body = json.dumps(data).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._std_headers()
        self.end_headers()
        self.wfile.write(body)

    def serve_page(self, name):
        try:
            data = (WEB / name).read_bytes()
        except OSError:
            raise ApiError(404, "{} is missing from {}".format(name, WEB))
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; script-src 'self' 'unsafe-inline'; "
                         "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
                         "media-src 'self' blob:; connect-src 'self'; "
                         "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        self._std_headers()
        self.end_headers()
        self.wfile.write(data)

    def send_file(self, target, inline):
        size = target.stat().st_size
        mime = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        inline_ok = inline and (mime in SAFE_INLINE or mime.startswith(("audio/", "video/")))
        start, end, status = 0, size - 1, 200
        rng = self.headers.get("Range")
        if rng and size > 0:
            m = re.fullmatch(r"bytes=(\d*)-(\d*)", rng.strip())
            if m and (m.group(1) or m.group(2)):
                if not m.group(1):
                    start = max(0, size - int(m.group(2)))
                else:
                    start = int(m.group(1))
                    if m.group(2):
                        end = min(int(m.group(2)), size - 1)
                if start > end or start >= size:
                    self.send_response(416)
                    self.send_header("Content-Range", "bytes */%d" % size)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                status = 206
        length = max(0, end - start + 1)
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        if status == 206:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        self.send_header("Content-Disposition",
                         "{}; filename*=UTF-8''{}".format(
                             "inline" if inline_ok else "attachment", quote(target.name)))
        self.send_header("Cache-Control", "no-store")
        self._std_headers()
        self.end_headers()
        try:
            with open(str(target), "rb") as f:
                f.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = f.read(min(65536, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except OSError:
            self.close_connection = True

    def read_json(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise ApiError(400, "Bad Content-Length")
        if length < 0 or length > MAX_JSON_BODY:
            self.close_connection = True
            raise ApiError(413, "Request body too large")
        if length == 0:
            return {}
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8"))
        except ValueError:
            raise ApiError(400, "Invalid JSON")
        if not isinstance(body, dict):
            raise ApiError(400, "JSON object expected")
        return body

    def handle_errors(self, func):
        try:
            func()
        except ApiError as e:
            self.send_json({"success": False, "error": e.message}, e.status)
        except (BrokenPipeError, ConnectionResetError, socket.timeout):
            self.close_connection = True
        except Exception:
            traceback.print_exc()
            try:
                self.send_json({"success": False, "error": "Internal server error"}, 500)
            except Exception:
                pass

    # ---- routing ----
    def do_GET(self):
        self.handle_errors(self._get)

    def do_POST(self):
        self.handle_errors(self._post)

    def _get(self):
        if not self.authenticate():
            return
        u = urlparse(self.path)
        path = u.path
        q = {k: v[0] for k, v in parse_qs(u.query, keep_blank_values=True).items()}

        if path in ("/", "/index.html"):
            return self.serve_page("index.html")
        if path in ("/android", "/android.html"):
            return self.serve_page("android.html")
        if path == "/favicon.ico":
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if path == "/api/status":
            return self.send_json(system_status(self.is_local()))
        if path == "/api/files":
            return self.send_json(api_files(q.get("path", "")))
        if path == "/api/search":
            return self.send_json(api_search(q.get("q", ""), q.get("path", "")))
        if path == "/api/download":
            target = safe_path(q.get("path", ""))
            if not target.is_file():
                raise ApiError(404, "File not found")
            return self.send_file(target, q.get("inline") == "1")

        if path.startswith("/api/android/"):
            name = path[len("/api/android/"):]
            simple = {"battery": ["termux-battery-status"],
                      "camera": ["termux-camera-info"],
                      "wifi": ["termux-wifi-connectioninfo"],
                      "volume": ["termux-volume"]}
            if name in simple:
                return self.send_json({"success": True, "data": run_termux(simple[name])})
            if name == "sensors":
                return self.send_json(api_sensors(q.get("read")))
            if name == "torch":
                return self.send_json({"success": True, "state": TORCH_STATE})
            if name == "apps":
                return self.send_json({"success": True,
                                       "data": [{"id": k, "name": v[0]} for k, v in APPS.items()]})
            if name == "tools":
                return self.send_json(api_tools())
        raise ApiError(404, "Not found")

    def _post(self):
        if not self.authenticate():
            return
        self.check_origin()
        u = urlparse(self.path)
        path = u.path
        q = {k: v[0] for k, v in parse_qs(u.query, keep_blank_values=True).items()}

        if path == "/api/upload":
            return self.send_json(self.handle_upload(q))
        if path == "/api/mkdir":
            b = self.read_json()
            return self.send_json(api_mkdir(str(b.get("path", "")), str(b.get("name", ""))))
        if path == "/api/delete":
            b = self.read_json()
            return self.send_json(api_delete(str(b.get("path", "")), b.get("recursive") is True))

        if path == "/api/android/app":
            self.require_hardware()
            b = self.read_json()
            return self.send_json(api_app(str(b.get("app", "")), str(b.get("action", ""))))
        if path == "/api/android/torch":
            self.require_hardware()
            return self.send_json(api_torch(str(self.read_json().get("state", ""))))
        if path == "/api/android/capture":
            self.require_hardware()
            b = self.read_json()
            return self.send_json(api_capture(str(b.get("camera", q.get("camera", "0")))))
        if path == "/api/android/microphone":
            self.require_hardware()
            try:
                seconds = int(self.read_json().get("seconds", 0))
            except (TypeError, ValueError):
                raise ApiError(400, "Invalid duration")
            return self.send_json(api_record(seconds))
        if path == "/api/android/microphone/stop":
            self.require_hardware()
            return self.send_json(api_record_stop())
        raise ApiError(404, "Not found")

    def handle_upload(self, q):
        name = clean_filename(q.get("name", ""))
        dest = safe_path(q["path"]) if "path" in q else UPLOADS_REAL
        if not dest.is_dir():
            raise ApiError(400, "Destination is not a folder")
        cl = self.headers.get("Content-Length")
        if cl is None:
            raise ApiError(411, "Content-Length required")
        try:
            length = int(cl)
        except ValueError:
            raise ApiError(400, "Bad Content-Length")
        if length <= 0 or length > MAX_UPLOAD:
            self.close_connection = True
            raise ApiError(413, "Upload must be between 1 byte and {} MB".format(MAX_UPLOAD // 1048576))
        if shutil.disk_usage(str(dest)).free < length + 50 * 1048576:
            self.close_connection = True
            raise ApiError(507, "Not enough free storage")
        tmp = dest / ".upload-{}.part".format(secrets.token_hex(6))
        try:
            remaining = length
            with open(str(tmp), "xb") as f:
                while remaining > 0:
                    chunk = self.rfile.read(min(65536, remaining))
                    if not chunk:
                        raise ApiError(400, "Upload interrupted")
                    f.write(chunk)
                    remaining -= len(chunk)
            target = unique_path(dest, name)
            os.replace(str(tmp), str(target))
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass
        return {"success": True, "filename": target.name, "path": rel_of(target), "size": length}


# --------------------------------------------------------------------------
# Startup
# --------------------------------------------------------------------------
def set_password_interactive():
    pw = getpass.getpass("New dashboard password (min {} chars): ".format(MIN_PASSWORD))
    if len(pw) < MIN_PASSWORD:
        raise SystemExit("Password too short.")
    if pw != getpass.getpass("Repeat password: "):
        raise SystemExit("Passwords do not match.")
    PW_FILE.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(PW_FILE), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(pw)
    os.chmod(str(PW_FILE), 0o600)
    print("Password saved to", PW_FILE)


def load_password():
    pw = os.environ.get("NAS_PASSWORD")
    if not pw and PW_FILE.is_file():
        pw = PW_FILE.read_text(encoding="utf-8").strip()
    if not pw and sys.stdin.isatty():
        pw = getpass.getpass("Dashboard password (min {} chars): ".format(MIN_PASSWORD))
    if not pw:
        raise SystemExit("No password set. Run: python server.py --set-password")
    if len(pw) < MIN_PASSWORD:
        raise SystemExit("Use a password of at least {} characters.".format(MIN_PASSWORD))
    return pw


def main():
    global HOST, PORT, ALLOW_REMOTE_HARDWARE, SHARED_REAL, UPLOADS_REAL, AUTH_VALUE

    ap = argparse.ArgumentParser(description="Termux Android NAS")
    ap.add_argument("--set-password", action="store_true", help="store the dashboard password")
    ap.add_argument("--local-only", action="store_true", help="listen on 127.0.0.1 only")
    ap.add_argument("--remote-hardware", action="store_true",
                    help="allow camera/microphone/flashlight from other devices")
    ap.add_argument("--port", type=int, help="port (default 8080)")
    args = ap.parse_args()

    if args.set_password:
        set_password_interactive()
        return
    if args.local_only:
        HOST = "127.0.0.1"
    if args.port:
        PORT = args.port
    if args.remote_hardware:
        ALLOW_REMOTE_HARDWARE = True

    if not SHARED.exists():
        raise SystemExit("Shared storage not found at {}.\nRun: termux-setup-storage".format(SHARED))
    SHARED_REAL = SHARED.resolve()
    UPLOADS.mkdir(parents=True, exist_ok=True)
    UPLOADS_REAL = UPLOADS.resolve()
    if UPLOADS_REAL != SHARED_REAL and SHARED_REAL not in UPLOADS_REAL.parents:
        raise SystemExit("Uploads folder must be inside shared storage.")

    for p in (SHARED_REAL, UPLOADS_REAL, HERE, WEB.resolve(), Path(__file__).resolve(),
              WEB.resolve() / "index.html", WEB.resolve() / "android.html"):
        PROTECTED.append(p)

    for page in ("index.html", "android.html"):
        if not (WEB / page).is_file():
            print("WARNING: {} not found in {}".format(page, WEB))

    AUTH_VALUE = ("Basic " + base64.b64encode(
        ("nas:" + load_password()).encode("utf-8")).decode("ascii")).encode("ascii")

    ip, _ = lan_address()
    print("=" * 46)
    print("  TERMUX ANDROID NAS")
    print("=" * 46)
    print("  Login        : user 'nas' + your password")
    print("  On the phone : http://127.0.0.1:{}/".format(PORT))
    print("                 http://127.0.0.1:{}/android".format(PORT))
    if HOST != "127.0.0.1":
        print("  On Wi-Fi     : http://{}:{}/".format(ip, PORT))
        print("  Hardware     : {}".format(
            "allowed from other devices" if ALLOW_REMOTE_HARDWARE else "this phone only"))
    else:
        print("  Mode         : local only (this phone)")
    print("  Storage root : {}".format(SHARED_REAL))
    print("  Uploads      : {}".format(UPLOADS_REAL))
    print("  Tip: run `termux-wake-lock` so Android keeps Termux alive.")
    print("  Ctrl+C to stop.")
    print("=" * 46)

    httpd = ThreadingHTTPServer((HOST, PORT), Handler)
    httpd.daemon_threads = True
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nNAS stopped.")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
