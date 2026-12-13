import socket

import config


def lan_address():
    try:
        import subprocess
        out = subprocess.check_output(
            ["ip", "-o", "-4", "addr", "show"],
            stderr=subprocess.DEVNULL,
            universal_newlines=True,
            timeout=3,
        )
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 4 and parts[2] == "inet":
                if parts[1].startswith(("wlan", "ap", "eth", "rndis", "swlan")):
                    return parts[3].split("/")[0], parts[1]
    except Exception:
        pass
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(("192.0.2.1", 9))
        ip = sock.getsockname()[0]
        sock.close()
        return ip, "unknown"
    except Exception:
        return "Unavailable", "Unknown"


def port_status():
    ports = {"SSH": 8022, "HTTP (this server)": config.PORT, "SMB": 445, "FTP": 2121}
    result = {}
    for name, port in ports.items():
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(0.4)
        try:
            sock.connect(("127.0.0.1", port))
            result[name] = {"port": port, "status": "ONLINE"}
        except Exception:
            result[name] = {"port": port, "status": "OFFLINE"}
        finally:
            sock.close()
    return result
