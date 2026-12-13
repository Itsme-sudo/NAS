#!/usr/bin/env python3
"""Termux Android NAS HTTP entry point."""

import argparse
import json
import mimetypes
import os
import re
import shutil
import socket
import sys
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

import config
from api.android import get_android
from api.files import api_delete, api_files, api_mkdir, api_search
from api.uploads import handle_upload
from core.auth import ApiError, authenticate_header, build_auth_value, load_password, set_password_interactive
from core.security import check_origin, is_local_address, require_hardware
from core.storage import safe_path
from core.system import system_status
from services.monitoring import lan_address
from services.termux import api_app, api_capture, api_record, api_record_stop, api_torch


class Handler(BaseHTTPRequestHandler):
    server_version = "TermuxNAS/2.0"
    sys_version = ""
    timeout = 120

    def log_message(self, fmt, *args):
        sys.stderr.write("[NAS] {} {}\n".format(self.client_address[0], fmt % args))

    def is_local(self):
        return is_local_address(self.client_address, self.connection)

    def authenticate(self):
        header = self.headers.get("Authorization", "")
        if authenticate_header(header):
            return True
        if header:
            time.sleep(1)
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="Termux NAS"')
        self.send_header("Content-Length", "0")
        self.end_headers()
        self.close_connection = True
        return False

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

    STATIC_TYPES = {
        ".css": "text/css; charset=utf-8",
        ".js": "application/javascript; charset=utf-8",
    }

    def serve_page(self, name):
        try:
            data = (config.WEB / name).read_bytes()
        except OSError:
            raise ApiError(404, "{} is missing".format(name))
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self' 'unsafe-inline'; "
            "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
            "media-src 'self' blob:; connect-src 'self'; "
            "frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
        )
        self._std_headers()
        self.end_headers()
        self.wfile.write(data)

    def serve_static(self, subdir, name):
        if not name or "/" in name or "\\" in name or "\x00" in name or name in (".", ".."):
            raise ApiError(404, "Not found")
        base_dir = (config.WEB / subdir).resolve()
        target = (base_dir / name).resolve()
        if target.parent != base_dir or target.suffix.lower() not in self.STATIC_TYPES:
            raise ApiError(404, "Not found")
        try:
            data = target.read_bytes()
        except OSError:
            raise ApiError(404, "Not found")
        self.send_response(200)
        self.send_header("Content-Type", self.STATIC_TYPES[target.suffix.lower()])
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self._std_headers()
        self.end_headers()
        self.wfile.write(data)

    def send_file(self, target, inline):
        size = target.stat().st_size
        mime = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        inline_ok = inline and (mime in config.SAFE_INLINE or mime.startswith(("audio/", "video/")))
        start, end, status = 0, size - 1, 200
        byte_range = self.headers.get("Range")
        if byte_range and size > 0:
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", byte_range.strip())
            if match and (match.group(1) or match.group(2)):
                if not match.group(1):
                    start = max(0, size - int(match.group(2)))
                else:
                    start = int(match.group(1))
                    if match.group(2):
                        end = min(int(match.group(2)), size - 1)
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
        self.send_header(
            "Content-Disposition",
            "{}; filename*=UTF-8''{}".format(
                "inline" if inline_ok else "attachment", quote(target.name)
            ),
        )
        self.send_header("Cache-Control", "no-store")
        self._std_headers()
        self.end_headers()
        try:
            with open(str(target), "rb") as stream:
                stream.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = stream.read(min(65536, remaining))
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
        if length < 0 or length > config.MAX_JSON_BODY:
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

    def handle_errors(self, function):
        try:
            function()
        except ApiError as error:
            self.send_json({"success": False, "error": error.message}, error.status)
        except (BrokenPipeError, ConnectionResetError, socket.timeout):
            self.close_connection = True
        except Exception:
            traceback.print_exc()
            try:
                self.send_json({"success": False, "error": "Internal server error"}, 500)
            except Exception:
                pass

    def do_GET(self):
        self.handle_errors(self._get)

    def do_POST(self):
        self.handle_errors(self._post)

    def _get(self):
        if not self.authenticate():
            return
        url = urlparse(self.path)
        path = url.path
        query = {key: value[0] for key, value in
                 parse_qs(url.query, keep_blank_values=True).items()}
        if path in ("/", "/index.html"):
            return self.serve_page("index.html")
        if path in ("/android", "/android.html"):
            return self.serve_page("android.html")
        if path.startswith("/css/"):
            return self.serve_static("css", path[len("/css/"):])
        if path.startswith("/js/"):
            return self.serve_static("js", path[len("/js/"):])
        if path == "/favicon.ico":
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if path == "/api/status":
            return self.send_json(system_status(self.is_local()))
        if path == "/api/files":
            return self.send_json(api_files(query.get("path", "")))
        if path == "/api/search":
            return self.send_json(api_search(query.get("q", ""), query.get("path", "")))
        if path == "/api/download":
            target = safe_path(query.get("path", ""))
            if not target.is_file():
                raise ApiError(404, "File not found")
            return self.send_file(target, query.get("inline") == "1")
        if path.startswith("/api/android/"):
            name = path[len("/api/android/"):]
            return self.send_json(get_android(name, query))
        raise ApiError(404, "Not found")

    def _post(self):
        if not self.authenticate():
            return
        check_origin(self.headers.get("Origin"), self.headers.get("Host"))
        url = urlparse(self.path)
        path = url.path
        query = {key: value[0] for key, value in
                 parse_qs(url.query, keep_blank_values=True).items()}
        if path == "/api/upload":
            return self.send_json(handle_upload(self, query))
        if path == "/api/mkdir":
            body = self.read_json()
            return self.send_json(api_mkdir(str(body.get("path", "")), str(body.get("name", ""))))
        if path == "/api/delete":
            body = self.read_json()
            return self.send_json(api_delete(str(body.get("path", "")), body.get("recursive") is True))
        if path == "/api/android/app":
            require_hardware(self.is_local())
            body = self.read_json()
            return self.send_json(api_app(str(body.get("app", "")), str(body.get("action", ""))))
        if path == "/api/android/torch":
            require_hardware(self.is_local())
            return self.send_json(api_torch(str(self.read_json().get("state", ""))))
        if path == "/api/android/capture":
            require_hardware(self.is_local())
            body = self.read_json()
            return self.send_json(api_capture(str(body.get("camera", query.get("camera", "0")))))
        if path == "/api/android/microphone":
            require_hardware(self.is_local())
            try:
                seconds = int(self.read_json().get("seconds", 0))
            except (TypeError, ValueError):
                raise ApiError(400, "Invalid duration")
            return self.send_json(api_record(seconds))
        if path == "/api/android/microphone/stop":
            require_hardware(self.is_local())
            return self.send_json(api_record_stop())
        raise ApiError(404, "Not found")


def configure_runtime():
    """Validate storage paths, populate protected paths, and load auth credentials."""
    if not config.SHARED.exists():
        raise SystemExit(
            "Shared storage not found at {}.\nRun: termux-setup-storage".format(config.SHARED)
        )
    config.SHARED_REAL = config.SHARED.resolve()
    config.UPLOADS.mkdir(parents=True, exist_ok=True)
    config.UPLOADS_REAL = config.UPLOADS.resolve()
    if (config.UPLOADS_REAL != config.SHARED_REAL
            and config.SHARED_REAL not in config.UPLOADS_REAL.parents):
        raise SystemExit("Uploads folder must be inside shared storage.")

    web_real = config.WEB.resolve()
    config.PROTECTED = [
        config.SHARED_REAL,
        config.UPLOADS_REAL,
        config.HERE,
        web_real,
        Path(__file__).resolve(),
        web_real / "index.html",
        web_real / "android.html",
        web_real / "css",
        web_real / "css" / "dashboard.css",
        web_real / "js",
        web_real / "js" / "dashboard.js",
    ]

    for page in ("index.html", "android.html"):
        if not (config.WEB / page).is_file():
            print("WARNING: {} not found".format(page))

    config.AUTH_VALUE = build_auth_value(load_password())


def main():
    parser = argparse.ArgumentParser(description="Termux Android NAS")
    parser.add_argument("--set-password", action="store_true")
    parser.add_argument("--local-only", action="store_true")
    parser.add_argument("--remote-hardware", action="store_true")
    parser.add_argument("--port", type=int)
    args = parser.parse_args()

    if args.set_password:
        set_password_interactive()
        return
    if args.local_only:
        config.HOST = "127.0.0.1"
    if args.port is not None:
        config.PORT = args.port
    if args.remote_hardware:
        config.ALLOW_REMOTE_HARDWARE = True

    configure_runtime()
    ip, _ = lan_address()
    print("=" * 46)
    print("  TERMUX ANDROID NAS")
    print("=" * 46)
    print("  Login        : user 'nas' + your password")
    print("  On the phone : http://127.0.0.1:{}/".format(config.PORT))
    print("                 http://127.0.0.1:{}/android".format(config.PORT))
    if config.HOST != "127.0.0.1":
        print("  On Wi-Fi     : http://{}:{}/".format(ip, config.PORT))
        print("  Hardware     : {}".format(
            "allowed from other devices" if config.ALLOW_REMOTE_HARDWARE else "this phone only"
        ))
    else:
        print("  Mode         : local only (this phone)")
    print("  Storage root : {}".format(config.SHARED_REAL))
    print("  Uploads      : {}".format(config.UPLOADS_REAL))
    print("  Tip: run `termux-wake-lock` so Android keeps Termux alive.")
    print("  Ctrl+C to stop.")
    print("=" * 46)

    httpd = ThreadingHTTPServer((config.HOST, config.PORT), Handler)
    httpd.daemon_threads = True
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nNAS stopped.")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
