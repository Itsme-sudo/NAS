import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config
from core.auth import ApiError, authenticate_header, build_auth_value, load_password
from core.security import check_origin, is_local_address, require_hardware
from core.storage import clean_filename, rel_of, safe_path, unique_path
from services import termux


class TestStorageHelpers(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name).resolve()
        self.shared = self.base / "shared"
        self.shared.mkdir()
        self.prev_shared_real = config.SHARED_REAL
        config.SHARED_REAL = self.shared

    def tearDown(self):
        config.SHARED_REAL = self.prev_shared_real
        self.tmp.cleanup()

    def test_safe_path_allows_inside_and_blocks_escape(self):
        sub = self.shared / "docs"
        sub.mkdir()
        self.assertEqual(safe_path("docs"), sub.resolve())
        self.assertEqual(safe_path("docs\\note.txt"), (sub / "note.txt").resolve())
        self.assertEqual(rel_of(sub), "docs")
        self.assertEqual(rel_of(self.shared), "")

        with self.assertRaises(ApiError) as ctx:
            safe_path("../outside")
        self.assertEqual(ctx.exception.status, 403)

        with self.assertRaises(ApiError) as ctx_nul:
            safe_path("bad\x00name")
        self.assertEqual(ctx_nul.exception.status, 400)

    def test_safe_path_blocks_symlink_escape(self):
        outside = self.base / "secret.txt"
        outside.write_text("secret", encoding="utf-8")
        link = self.shared / "leak.txt"
        try:
            os.symlink(str(outside), str(link))
        except (OSError, NotImplementedError):
            self.skipTest("Symlinks unavailable in this environment")
        with self.assertRaises(ApiError) as ctx:
            safe_path("leak.txt")
        self.assertEqual(ctx.exception.status, 403)

    def test_clean_filename_and_unique_path(self):
        self.assertEqual(clean_filename("dir/my:file?.txt"), "my_file_.txt")
        with self.assertRaises(ApiError):
            clean_filename("...")
        with self.assertRaises(ApiError):
            clean_filename("a" * 201)

        (self.shared / "pic.jpg").write_bytes(b"1")
        (self.shared / "pic (1).jpg").write_bytes(b"2")
        self.assertEqual(unique_path(self.shared, "pic.jpg").name, "pic (2).jpg")


class TestAuthAndSecurity(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.prev_pw_file = config.PW_FILE
        self.prev_auth = config.AUTH_VALUE
        self.prev_remote = config.ALLOW_REMOTE_HARDWARE
        config.PW_FILE = Path(self.tmp.name) / "password"

    def tearDown(self):
        config.PW_FILE = self.prev_pw_file
        config.AUTH_VALUE = self.prev_auth
        config.ALLOW_REMOTE_HARDWARE = self.prev_remote
        self.tmp.cleanup()

    def test_auth_header_and_load_password(self):
        config.AUTH_VALUE = build_auth_value("supersecret1")
        self.assertTrue(authenticate_header(config.AUTH_VALUE.decode("ascii")))
        self.assertFalse(authenticate_header("Basic d3Jvbmc="))

        with mock.patch.dict(os.environ, {"NAS_PASSWORD": "envpassword1"}):
            self.assertEqual(load_password(), "envpassword1")

        config.PW_FILE.write_text("filepassword1\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("NAS_PASSWORD", None)
            self.assertEqual(load_password(), "filepassword1")

        config.PW_FILE.write_text("short", encoding="utf-8")
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("NAS_PASSWORD", None)
            with self.assertRaises(SystemExit):
                load_password()

    def test_origin_and_hardware_guards(self):
        check_origin(None, "127.0.0.1:8080")
        check_origin("http://127.0.0.1:8080", "127.0.0.1:8080")
        with self.assertRaises(ApiError) as ctx_null:
            check_origin("null", "127.0.0.1:8080")
        self.assertEqual(ctx_null.exception.status, 403)
        with self.assertRaises(ApiError) as ctx_bad:
            check_origin("http://evil.example", "127.0.0.1:8080")
        self.assertEqual(ctx_bad.exception.status, 403)

        config.ALLOW_REMOTE_HARDWARE = False
        require_hardware(True)
        with self.assertRaises(ApiError) as ctx_hw:
            require_hardware(False)
        self.assertEqual(ctx_hw.exception.status, 403)

        config.ALLOW_REMOTE_HARDWARE = True
        require_hardware(False)

        fake_conn = mock.Mock()
        fake_conn.getsockname.return_value = ("192.168.1.50", 8080)
        self.assertTrue(is_local_address(("127.0.0.1", 5555), fake_conn))
        self.assertTrue(is_local_address(("192.168.1.50", 5555), fake_conn))
        self.assertFalse(is_local_address(("192.168.1.99", 5555), fake_conn))


class TestTermuxServices(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.shared = Path(self.tmp.name).resolve()
        self.uploads = self.shared / "uploads"
        self.uploads.mkdir()
        self.prev_shared_real = config.SHARED_REAL
        self.prev_uploads_real = config.UPLOADS_REAL
        self.prev_torch = config.TORCH_STATE
        config.SHARED_REAL = self.shared
        config.UPLOADS_REAL = self.uploads
        config.TORCH_STATE = "unknown"

    def tearDown(self):
        config.SHARED_REAL = self.prev_shared_real
        config.UPLOADS_REAL = self.prev_uploads_real
        config.TORCH_STATE = self.prev_torch
        self.tmp.cleanup()

    def test_run_termux_error_mapping(self):
        with mock.patch("services.termux.subprocess.run", side_effect=FileNotFoundError):
            with self.assertRaises(ApiError) as ctx:
                termux.run_termux(["termux-battery-status"])
            self.assertEqual(ctx.exception.status, 501)

        with mock.patch("services.termux.subprocess.run", side_effect=subprocess.TimeoutExpired("cmd", 5)):
            with self.assertRaises(ApiError) as ctx:
                termux.run_termux(["termux-battery-status"])
            self.assertEqual(ctx.exception.status, 504)

        bad_proc = subprocess.CompletedProcess(["termux-battery-status"], 1, stdout="", stderr="perm denied")
        with mock.patch("services.termux.subprocess.run", return_value=bad_proc):
            with self.assertRaises(ApiError) as ctx:
                termux.run_termux(["termux-battery-status"])
            self.assertEqual(ctx.exception.status, 502)

    def test_torch_capture_sensors_and_app(self):
        ok_proc = subprocess.CompletedProcess(["cmd"], 0, stdout="", stderr="")
        with mock.patch("services.termux.subprocess.run", return_value=ok_proc):
            res = termux.api_torch("on")
            self.assertEqual(res["state"], "on")
            self.assertEqual(config.TORCH_STATE, "on")

        with self.assertRaises(ApiError) as ctx_torch:
            termux.api_torch("blink")
        self.assertEqual(ctx_torch.exception.status, 400)

        def fake_capture(cmd, **kwargs):
            Path(cmd[-1]).write_bytes(b"\xff\xd8\xff\xe0test")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        with mock.patch("services.termux.subprocess.run", side_effect=fake_capture):
            cap = termux.api_capture("0")
            self.assertTrue(cap["success"])
            self.assertTrue(cap["filename"].startswith("photo_"))
            self.assertIn("inline=1", cap["url"])

        with self.assertRaises(ApiError) as ctx_cam:
            termux.api_capture("abc")
        self.assertEqual(ctx_cam.exception.status, 400)

        with mock.patch("services.termux.shutil.which", return_value=None):
            with self.assertRaises(ApiError) as ctx_stop:
                termux.api_app("chrome", "stop")
            self.assertEqual(ctx_stop.exception.status, 501)

        with mock.patch("services.termux.subprocess.run", return_value=ok_proc) as run_mock:
            app_res = termux.api_app("settings", "start")
            self.assertTrue(app_res["success"])
            self.assertEqual(run_mock.call_args[0][0][0], "am")


if __name__ == "__main__":
    unittest.main()
