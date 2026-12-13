import os
import stat as statmod
import shutil
import time
from pathlib import Path

import config
from core.auth import ApiError
from core.storage import clean_filename, rel_of, safe_path


def api_files(rel):
    directory = safe_path(rel)
    if not directory.is_dir():
        raise ApiError(400, "Not a directory")
    try:
        entries = list(directory.iterdir())
    except PermissionError:
        raise ApiError(403, "Permission denied")
    entries.sort(key=lambda path: (not path.is_dir(), path.name.lower()))
    items = []
    for path in entries[:config.LIST_LIMIT]:
        try:
            stat = path.stat()
        except OSError:
            continue
        is_directory = statmod.S_ISDIR(stat.st_mode)
        items.append({
            "name": path.name,
            "directory": is_directory,
            "size": 0 if is_directory else stat.st_size,
            "modified": int(stat.st_mtime),
        })
    return {
        "success": True,
        "path": rel_of(directory),
        "parent": None if directory == config.SHARED_REAL else rel_of(directory.parent),
        "files": items,
        "total": len(entries),
        "truncated": len(entries) > config.LIST_LIMIT,
    }


def api_search(query, rel):
    query = (query or "").strip().lower()
    if len(query) < 2:
        raise ApiError(400, "Search text must have at least 2 characters")
    root = safe_path(rel)
    if not root.is_dir():
        raise ApiError(400, "Not a directory")
    results = []
    truncated = False
    deadline = time.time() + 6
    for dirpath, dirnames, filenames in os.walk(str(root)):
        if time.time() > deadline:
            truncated = True
            break
        for name in dirnames + filenames:
            if query in name.lower():
                full = Path(dirpath) / name
                try:
                    stat = full.stat()
                except OSError:
                    continue
                is_directory = statmod.S_ISDIR(stat.st_mode)
                results.append({
                    "name": name,
                    "path": rel_of(full),
                    "directory": is_directory,
                    "size": 0 if is_directory else stat.st_size,
                    "modified": int(stat.st_mtime),
                })
                if len(results) >= config.SEARCH_LIMIT:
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
    for protected in config.PROTECTED:
        if target == protected or target in protected.parents:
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
