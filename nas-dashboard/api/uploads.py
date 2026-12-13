import os
import secrets
import shutil

import config
from core.auth import ApiError
from core.storage import clean_filename, rel_of, safe_path, unique_path


def handle_upload(handler, query):
    name = clean_filename(query.get("name", ""))
    destination = safe_path(query["path"]) if "path" in query else config.UPLOADS_REAL
    if not destination.is_dir():
        raise ApiError(400, "Destination is not a folder")
    content_length = handler.headers.get("Content-Length")
    if content_length is None:
        raise ApiError(411, "Content-Length required")
    try:
        length = int(content_length)
    except ValueError:
        raise ApiError(400, "Bad Content-Length")
    if length <= 0 or length > config.MAX_UPLOAD:
        handler.close_connection = True
        raise ApiError(413, "Upload must be between 1 byte and {} MB".format(config.MAX_UPLOAD // 1048576))
    if shutil.disk_usage(str(destination)).free < length + 50 * 1048576:
        handler.close_connection = True
        raise ApiError(507, "Not enough free storage")
    tmp = destination / ".upload-{}.part".format(secrets.token_hex(6))
    try:
        remaining = length
        with open(str(tmp), "xb") as f:
            while remaining > 0:
                chunk = handler.rfile.read(min(65536, remaining))
                if not chunk:
                    raise ApiError(400, "Upload interrupted")
                f.write(chunk)
                remaining -= len(chunk)
        target = unique_path(destination, name)
        os.replace(str(tmp), str(target))
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    return {"success": True, "filename": target.name, "path": rel_of(target), "size": length}
