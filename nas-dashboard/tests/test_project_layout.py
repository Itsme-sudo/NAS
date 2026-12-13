import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_requested_modules_exist():
    required = [
        "server.py",
        "config.py",
        "core/auth.py",
        "core/storage.py",
        "core/system.py",
        "core/security.py",
        "api/files.py",
        "api/uploads.py",
        "api/android.py",
        "services/termux.py",
        "services/monitoring.py",
        "www/index.html",
        "www/android.html",
        "www/css/dashboard.css",
        "www/js/dashboard.js",
        "requirements.txt",
        "README.md",
        "LICENSE",
    ]
    missing = [path for path in required if not (ROOT / path).is_file()]
    assert not missing, "Missing: " + ", ".join(missing)


class TestProjectLayout(unittest.TestCase):
    def test_requested_modules_exist(self):
        test_requested_modules_exist()

    def test_frontend_android7_compatibility(self):
        frontend_files = [
            ROOT / "www" / "index.html",
            ROOT / "www" / "android.html",
            ROOT / "www" / "css" / "dashboard.css",
            ROOT / "www" / "js" / "dashboard.js",
        ]
        hazards = [
            (r"\?\.", "optional chaining (?.)"),
            (r"\?\?", "nullish coalescing (??)"),
            (r"\breplaceChildren\s*\(", "Element.replaceChildren()"),
            (r"\bcolor-mix\s*\(", "CSS color-mix()"),
            (r"\binset\s*:", "CSS inset property"),
            (r"\baspect-ratio\s*:", "CSS aspect-ratio"),
            (r"\boverflow-wrap\s*:\s*anywhere\b", "CSS overflow-wrap: anywhere"),
        ]
        for path in frontend_files:
            content = path.read_text(encoding="utf-8")
            for pattern, label in hazards:
                self.assertIsNone(
                    re.search(pattern, content),
                    "{} found in {}".format(label, path.name),
                )


if __name__ == "__main__":
    unittest.main()
