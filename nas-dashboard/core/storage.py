import os
import re
import stat as statmod
from pathlib import Path
from urllib.parse import quote

import config
from core.auth import ApiError


def safe_path(rel):
    rel = (rel or "").replace("\\", "/").strip("/")
    if "\x00" in rel:
        raise ApiError(400, "Invalid path")
    target = (config.SHARED_REAL / rel).resolve()
    if target != config.SHARED_REAL and config.SHARED_REAL not in target.parents:
        raise ApiError(403, "Path is outside shared storage")
    return target


def rel_of(path):
    path = Path(path)
    if path == config.SHARED_REAL:
        return ""
    return path.relative_to(config.SHARED_REAL).as_posix()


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


def download_url(rel, inline=False):
    url = "/api/download?path=" + quote(rel)
    return url + "&inline=1" if inline else url
