import config
from core.auth import ApiError
from services.termux import (
    api_app,
    api_capture,
    api_record,
    api_record_stop,
    api_sensors,
    api_tools,
    api_torch,
    run_termux,
)


SIMPLE_COMMANDS = {
    "battery": ["termux-battery-status"],
    "camera": ["termux-camera-info"],
    "wifi": ["termux-wifi-connectioninfo"],
    "volume": ["termux-volume"],
}


def get_android(name, query):
    if name in SIMPLE_COMMANDS:
        return {"success": True, "data": run_termux(SIMPLE_COMMANDS[name])}
    if name == "sensors":
        return api_sensors(query.get("read"))
    if name == "torch":
        return {"success": True, "state": config.TORCH_STATE}
    if name == "apps":
        return {"success": True,
                "data": [{"id": key, "name": value[0]} for key, value in config.APPS.items()]}
    if name == "tools":
        return api_tools()
    raise ApiError(404, "Not found")
