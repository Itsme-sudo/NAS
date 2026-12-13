import http.client
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config
import server


class QuietHandler(server.Handler):
    def log_message(self, fmt, *args):
        pass


class TestHttpServer(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name).resolve()
        self.shared = self.base / "shared"
        self.shared.mkdir()

        self.saved = {
            "SHARED": config.SHARED,
            "UPLOADS": config.UPLOADS,
            "WEB": config.WEB,
            "PW_FILE": config.PW_FILE,
            "PROTECTED": list(config.PROTECTED),
            "SHARED_REAL": config.SHARED_REAL,
            "UPLOADS_REAL": config.UPLOADS_REAL,
            "AUTH_VALUE": config.AUTH_VALUE,
            "MAX_UPLOAD": config.MAX_UPLOAD,
            "ALLOW_REMOTE_HARDWARE": config.ALLOW_REMOTE_HARDWARE,
        }

        config.SHARED = self.shared
        config.UPLOADS = self.shared / "uploads"
        config.WEB = ROOT / "www"
        config.PW_FILE = self.base / "password"
        config.MAX_UPLOAD = 1024 * 1024
        config.ALLOW_REMOTE_HARDWARE = False

        with mock.patch.dict(os.environ, {"NAS_PASSWORD": "testpassword123"}):
            server.configure_runtime()

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.auth_headers = {"Authorization": config.AUTH_VALUE.decode("ascii")}

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)
        for key, value in self.saved.items():
            setattr(config, key, value)
        self.tmp.cleanup()

    def request(self, method, path, body=None, headers=None, auth=True):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        req_headers = {}
        if auth:
            req_headers.update(self.auth_headers)
        if headers:
            req_headers.update(headers)
        conn.request(method, path, body=body, headers=req_headers)
        resp = conn.getresponse()
        data = resp.read()
        resp_headers = dict(resp.getheaders())
        conn.close()
        return resp.status, resp_headers, data

    def test_auth_pages_and_static_assets(self):
        status, hdrs, _ = self.request("GET", "/", auth=False)
        self.assertEqual(status, 401)
        self.assertIn("Basic", hdrs.get("WWW-Authenticate", ""))

        for route, expected_ct in (
            ("/", "text/html"),
            ("/android", "text/html"),
            ("/css/dashboard.css", "text/css"),
            ("/js/dashboard.js", "application/javascript"),
        ):
            status, hdrs, body = self.request("GET", route)
            self.assertEqual(status, 200, route)
            self.assertIn(expected_ct, hdrs.get("Content-Type", ""))
            self.assertEqual(hdrs.get("X-Content-Type-Options"), "nosniff")
            self.assertTrue(len(body) > 0)

        for bad_route in ("/css/../server.py", "/js/missing.js", "/css/sub/a.css"):
            status, _, _ = self.request("GET", bad_route)
            self.assertEqual(status, 404, bad_route)

    def test_status_and_origin_check(self):
        status, _, body = self.request("GET", "/api/status")
        self.assertEqual(status, 200)
        payload = json.loads(body.decode("utf-8"))
        self.assertTrue(payload["success"])
        self.assertTrue(payload["is_local"])
        self.assertIn("Internal storage", payload["storage"])

        status, _, _ = self.request(
            "POST",
            "/api/mkdir",
            body=json.dumps({"path": "", "name": "blocked"}),
            headers={"Origin": "http://evil.example", "Content-Type": "application/json"},
        )
        self.assertEqual(status, 403)

    def test_file_lifecycle_upload_range_and_protected_delete(self):
        status, _, body = self.request(
            "POST",
            "/api/mkdir",
            body=json.dumps({"path": "", "name": "folder"}),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 200)
        self.assertTrue((self.shared / "folder").is_dir())

        status, _, body = self.request(
            "POST",
            "/api/upload?name=hello.txt&path=folder",
            body=b"0123456789",
            headers={"Content-Type": "application/octet-stream"},
        )
        self.assertEqual(status, 200)
        up = json.loads(body.decode("utf-8"))
        self.assertEqual(up["filename"], "hello.txt")

        # Duplicate filename gets numbered
        status, _, body = self.request(
            "POST",
            "/api/upload?name=hello.txt&path=folder",
            body=b"abcdefghij",
            headers={"Content-Type": "application/octet-stream"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body.decode("utf-8"))["filename"], "hello (1).txt")

        # Oversized upload rejected
        status, _, _ = self.request(
            "POST",
            "/api/upload?name=big.bin&path=folder",
            body=b"x" * 10,
            headers={"Content-Length": str(config.MAX_UPLOAD + 1)},
        )
        self.assertEqual(status, 413)

        # Listing & search
        status, _, body = self.request("GET", "/api/files?path=folder")
        self.assertEqual(status, 200)
        self.assertEqual(len(json.loads(body.decode("utf-8"))["files"]), 2)

        status, _, body = self.request("GET", "/api/search?q=hello&path=folder")
        self.assertEqual(status, 200)
        self.assertEqual(len(json.loads(body.decode("utf-8"))["results"]), 2)

        # Byte-range download
        status, hdrs, body = self.request(
            "GET",
            "/api/download?path=folder/hello.txt&inline=1",
            headers={"Range": "bytes=2-5"},
        )
        self.assertEqual(status, 206)
        self.assertEqual(body, b"2345")
        self.assertEqual(hdrs.get("Content-Range"), "bytes 2-5/10")
        self.assertTrue(hdrs.get("Content-Disposition", "").startswith("inline;"))

        status, _, _ = self.request(
            "GET",
            "/api/download?path=folder/hello.txt",
            headers={"Range": "bytes=99-120"},
        )
        self.assertEqual(status, 416)

        # HTML inline forced to attachment
        (self.shared / "folder" / "xss.html").write_text("<h1>x</h1>", encoding="utf-8")
        status, hdrs, _ = self.request("GET", "/api/download?path=folder/xss.html&inline=1")
        self.assertEqual(status, 200)
        self.assertTrue(hdrs.get("Content-Disposition", "").startswith("attachment;"))

        # Protected uploads folder cannot be deleted
        status, _, _ = self.request(
            "POST",
            "/api/delete",
            body=json.dumps({"path": "uploads", "recursive": True}),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 403)

        # Non-empty folder requires recursive=True
        status, _, _ = self.request(
            "POST",
            "/api/delete",
            body=json.dumps({"path": "folder", "recursive": False}),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 409)

        status, _, _ = self.request(
            "POST",
            "/api/delete",
            body=json.dumps({"path": "folder", "recursive": True}),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 200)
        self.assertFalse((self.shared / "folder").exists())

    def test_android_routes_and_remote_hardware_gate(self):
        fake_proc = subprocess.CompletedProcess(["termux-battery-status"], 0, stdout='{"percentage": 88}', stderr="")
        with mock.patch("services.termux.subprocess.run", return_value=fake_proc):
            status, _, body = self.request("GET", "/api/android/battery")
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body.decode("utf-8"))["data"]["percentage"], 88)

            status, _, body = self.request(
                "POST",
                "/api/android/torch",
                body=json.dumps({"state": "on"}),
                headers={"Content-Type": "application/json"},
            )
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body.decode("utf-8"))["state"], "on")

        with mock.patch.object(QuietHandler, "is_local", return_value=False):
            status, _, _ = self.request(
                "POST",
                "/api/android/torch",
                body=json.dumps({"state": "off"}),
                headers={"Content-Type": "application/json"},
            )
            self.assertEqual(status, 403)


if __name__ == "__main__":
    unittest.main()
