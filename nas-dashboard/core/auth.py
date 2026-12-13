import base64
import getpass
import hmac
import os
import sys

import config


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def set_password_interactive():
    pw = getpass.getpass("New dashboard password (min {} chars): ".format(config.MIN_PASSWORD))
    if len(pw) < config.MIN_PASSWORD:
        raise SystemExit("Password too short.")
    if pw != getpass.getpass("Repeat password: "):
        raise SystemExit("Passwords do not match.")
    config.PW_FILE.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(config.PW_FILE), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(pw)
    os.chmod(str(config.PW_FILE), 0o600)
    print("Password saved to", config.PW_FILE)


def load_password():
    pw = os.environ.get("NAS_PASSWORD")
    if not pw and config.PW_FILE.is_file():
        pw = config.PW_FILE.read_text(encoding="utf-8").strip()
    if not pw and sys.stdin.isatty():
        pw = getpass.getpass("Dashboard password (min {} chars): ".format(config.MIN_PASSWORD))
    if not pw:
        raise SystemExit("No password set. Run: python server.py --set-password")
    if len(pw) < config.MIN_PASSWORD:
        raise SystemExit("Use a password of at least {} characters.".format(config.MIN_PASSWORD))
    return pw


def build_auth_value(password):
    token = ("nas:" + password).encode("utf-8")
    return ("Basic " + base64.b64encode(token).decode("ascii")).encode("ascii")


def authenticate_header(header):
    return hmac.compare_digest(header.encode("utf-8", "replace"), config.AUTH_VALUE)
