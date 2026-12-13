import os
import platform
import shutil
import socket
import time
import threading

import config
from core.storage import rel_of
from services.monitoring import lan_address, port_status

_cpu_prev = None
_cpu_lock = threading.Lock()


def read_cpu():
    global _cpu_prev
    try:
        with open("/proc/stat") as f:
            vals = [int(x) for x in f.readline().split()[1:]]
    except Exception:
        return None
    idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
    total = sum(vals)
    with _cpu_lock:
        prev = _cpu_prev
        _cpu_prev = (total, idle)
    if not prev:
        return 0.0
    dt, di = total - prev[0], idle - prev[1]
    if dt <= 0:
        return 0.0
    return round(max(0.0, min(100.0, 100.0 * (dt - di) / dt)), 1)


def read_memory():
    try:
        data = {}
        with open("/proc/meminfo") as f:
            for line in f:
                parts = line.split()
                if len(parts) >= 2:
                    data[parts[0].rstrip(":")] = int(parts[1]) * 1024
        total = data.get("MemTotal", 0)
        avail = data.get("MemAvailable", data.get("MemFree", 0))
        used = max(0, total - avail)
        return {"total": total, "used": used, "free": avail,
                "percent": round(used * 100.0 / total, 1) if total else 0}
    except Exception:
        return {}


def read_uptime():
    try:
        with open("/proc/uptime") as f:
            seconds = int(float(f.read().split()[0]))
    except Exception:
        seconds = int(time.time() - config.START_TIME)
        return "{}d {}h {}m (server)".format(
            seconds // 86400, seconds % 86400 // 3600, seconds % 3600 // 60
        )
    return "{}d {}h {}m".format(
        seconds // 86400, seconds % 86400 // 3600, seconds % 3600 // 60
    )


def storage_status():
    result = {}
    for name, path in (("Internal storage", config.SHARED_REAL), ("Termux home", config.HOME)):
        try:
            usage = shutil.disk_usage(str(path))
            result[name] = {
                "total": usage.total,
                "used": usage.used,
                "free": usage.free,
                "percent": round(usage.used * 100.0 / usage.total, 1) if usage.total else 0,
            }
        except Exception:
            result[name] = {"error": "Unavailable"}
    return result


def system_status(is_local):
    ip, iface = lan_address()
    try:
        load = round(os.getloadavg()[0], 2)
    except Exception:
        load = None
    return {
        "success": True,
        "cpu": read_cpu(),
        "load": load,
        "memory": read_memory(),
        "storage": storage_status(),
        "network": {"hostname": socket.gethostname(), "ip": ip, "interface": iface},
        "services": port_status(),
        "uptime": read_uptime(),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "port": config.PORT,
        "max_upload": config.MAX_UPLOAD,
        "uploads_path": rel_of(config.UPLOADS_REAL),
        "is_local": is_local,
        "hardware_allowed": is_local or config.ALLOW_REMOTE_HARDWARE,
    }
