from urllib.parse import urlparse

from core.auth import ApiError
import config


def is_local_address(client_address, connection):
    client = client_address[0]
    if client in ("127.0.0.1", "::1"):
        return True
    try:
        return client == connection.getsockname()[0]
    except Exception:
        return False


def require_hardware(is_local):
    if not (is_local or config.ALLOW_REMOTE_HARDWARE):
        raise ApiError(
            403,
            "Camera, microphone and flashlight can only be used from the phone itself. "
            "Start the server with NAS_REMOTE_HARDWARE=1 to allow other devices.",
        )


def check_origin(origin, host):
    if origin and origin != "null":
        if urlparse(origin).netloc != (host or ""):
            raise ApiError(403, "Cross-site request blocked")
    elif origin == "null":
        raise ApiError(403, "Cross-site request blocked")
