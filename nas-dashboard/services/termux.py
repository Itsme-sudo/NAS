import json
import re
import shutil
import subprocess
import time
from datetime import datetime

import config
from core.auth import ApiError
from core.storage import download_url, rel_of


def timestamp():
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def run_termux(cmd, timeout=15, parse_json=True):
    try:
        process = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            timeout=timeout,
        )
    except FileNotFoundError:
        raise ApiError(501, "{} not found. Run: pkg install termux-api".format(cmd[0]))
    except subprocess.TimeoutExpired:
        raise ApiError(
            504,
            "{} timed out. Install the separate Termux:API Android app "
            "and grant the needed permission.".format(cmd[0]),
        )
    out = (process.stdout or "").strip()
    err = (process.stderr or "").strip()
    if process.returncode != 0:
        raise ApiError(502, "{} failed: {}".format(cmd[0], err or out or "exit code %d" % process.returncode))
    if not parse_json:
        return out
    if not out:
        return {}
    try:
        return json.loads(out)
    except ValueError:
        return {"raw": out}


def api_capture(camera):
    if not re.fullmatch(r"\d+", camera or ""):
        raise ApiError(400, "Invalid camera id")
    if not config.HW_LOCK.acquire(False):
        raise ApiError(409, "Another camera or microphone action is running")
    try:
        config.UPLOADS_REAL.mkdir(parents=True, exist_ok=True)
        target = config.UPLOADS_REAL / "photo_{}_cam{}.jpg".format(timestamp(), camera)
        run_termux(["termux-camera-photo", "-c", camera, str(target)], timeout=40, parse_json=False)
        if not target.is_file() or target.stat().st_size == 0:
            raise ApiError(500, "Camera command finished but no photo was created.")
        rel = rel_of(target)
        return {"success": True, "filename": target.name, "path": rel,
                "size": target.stat().st_size,
                "url": download_url(rel, True), "download": download_url(rel)}
    finally:
        config.HW_LOCK.release()


def mic_is_recording():
    info = run_termux(["termux-microphone-record", "-i"], timeout=8)
    return bool(isinstance(info, dict) and info.get("isRecording"))


def api_record(seconds):
    if seconds not in (5, 10, 20, 30, 60):
        raise ApiError(400, "Duration must be 5, 10, 20, 30 or 60 seconds")
    if not config.HW_LOCK.acquire(False):
        raise ApiError(409, "Another camera or microphone action is running")
    try:
        if mic_is_recording():
            raise ApiError(409, "The microphone is already recording")
        config.UPLOADS_REAL.mkdir(parents=True, exist_ok=True)
        target = config.UPLOADS_REAL / "recording_{}.m4a".format(timestamp())
        run_termux(["termux-microphone-record", "-f", str(target),
                    "-l", str(seconds), "-e", "aac"], timeout=12, parse_json=False)
        started = time.time()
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
            raise ApiError(500, "Recording finished but no audio file was created.")
        rel = rel_of(target)
        return {"success": True, "filename": target.name, "path": rel,
                "size": target.stat().st_size, "seconds": seconds,
                "url": download_url(rel, True), "download": download_url(rel)}
    finally:
        config.HW_LOCK.release()


def api_record_stop():
    run_termux(["termux-microphone-record", "-q"], timeout=8, parse_json=False)
    return {"success": True, "message": "Stop requested"}


def api_torch(state):
    if state not in ("on", "off"):
        raise ApiError(400, "State must be 'on' or 'off'")
    run_termux(["termux-torch", state], timeout=10, parse_json=False)
    config.TORCH_STATE = state
    return {"success": True, "state": state}


def api_sensors(read_name):
    listing = run_termux(["termux-sensor", "-l"], timeout=12)
    names = listing.get("sensors", []) if isinstance(listing, dict) else []
    if not read_name:
        return {"success": True, "data": {"sensors": names}}
    if read_name not in names:
        raise ApiError(400, "Unknown sensor")
    return {"success": True, "data": run_termux(
        ["termux-sensor", "-s", read_name, "-n", "1"], timeout=15
    )}


def api_app(app_id, action):
    if app_id not in config.APPS:
        raise ApiError(400, "Unknown app")
    label, package, activity = config.APPS[app_id]
    if action == "start":
        cmd = ["am", "start", "-n", "{}/{}".format(package, activity)]
    elif action == "stop":
        stop = "am force-stop " + package
        if shutil.which("su"):
            cmd = ["su", "-c", stop]
        elif shutil.which("adb"):
            cmd = ["adb", "shell", stop]
        else:
            raise ApiError(501, "Closing apps needs root or ADB.")
    else:
        raise ApiError(400, "Action must be 'start' or 'stop'")
    try:
        process = subprocess.run(
            cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, universal_newlines=True, timeout=15
        )
    except FileNotFoundError:
        raise ApiError(501, "{} not found".format(cmd[0]))
    except subprocess.TimeoutExpired:
        raise ApiError(504, "The command timed out")
    out = (process.stdout or "").strip()
    if process.returncode != 0 or re.search(r"^(Error|Exception)|SecurityException", out, re.M):
        raise ApiError(502, out[-300:] or "Command failed")
    return {"success": True, "app": label, "action": action}


def api_tools():
    return {"success": True,
            "data": {tool: shutil.which(tool) is not None for tool in config.TERMUX_TOOLS}}
