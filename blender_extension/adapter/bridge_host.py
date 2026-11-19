"""Hosts the agent bridge inside Blender: starts/stops the loopback server and pumps its jobs on the
main thread with a persistent ``bpy.app.timers`` function (M4, plan section 14.3).

Off by default: only a person (button in the Agent Bridge panel) or a script running inside Blender
can start it. Stopping the bridge, disabling the extension or quitting Blender closes the socket
and removes the connection file.
"""

from __future__ import annotations

from typing import Any, Callable

import bpy

from ..vendor_core.motionbridge_core.bridge import (
    BridgeServer,
    default_connection_file,
    write_connection_file,
)
from ..vendor_core.motionbridge_core.errors import MBError
from ..vendor_core.motionbridge_core.version import PLUGIN_VERSION
from . import capture

PUMP_INTERVAL = 0.02
_server: BridgeServer | None = None
_executor: Callable[[str, dict], Any] | None = None
_package = ""


def _pump() -> float | None:
    if _server is None:
        return None
    if not _server.alive:  # stopped from a network thread (too many bad tokens)
        stop()
        return None
    _server.pump()
    return PUMP_INTERVAL


def _execute(method: str, params: dict) -> Any:
    assert _executor is not None
    if method == "capture":
        return capture.capture(params, _package)
    return _executor(method, params)


def start(executor: Callable[[str, dict], Any], package: str, port: int = 0) -> dict[str, Any]:
    """Start the bridge (idempotent). ``executor`` handles 'execute' and 'execute_batch'."""
    global _server, _executor, _package
    if _server is not None and _server.alive:
        return info()
    _executor, _package = executor, package
    try:
        _server = BridgeServer(_execute, port=port).start()
    except OSError as exc:
        raise MBError("FILE_ACCESS_DENIED", f"Could not open the local bridge port: {exc.strerror}.", {"port": port}) from exc
    details = dict(_server.connection_info(), blender=bpy.app.version_string, motionbridge=PLUGIN_VERSION,
                   file=bpy.data.filepath or None)
    write_connection_file(default_connection_file(), details)
    if not bpy.app.timers.is_registered(_pump):
        bpy.app.timers.register(_pump, first_interval=PUMP_INTERVAL, persistent=True)
    return info()


def stop() -> None:
    global _server
    server, _server = _server, None
    if bpy.app.timers.is_registered(_pump):
        bpy.app.timers.unregister(_pump)
    if server is not None:
        server.stop()
        path = default_connection_file()
        try:
            from ..vendor_core.motionbridge_core.bridge import read_connection_file

            current = read_connection_file(path)
            if current is not None and current.get("port") == server.port:
                path.unlink()
        except OSError:
            pass


def running() -> bool:
    return _server is not None and _server.alive


def info() -> dict[str, Any]:
    if _server is None:
        return {"running": False, "connection_file": str(default_connection_file())}
    status = _server.status()
    return {"running": status["alive"], "port": status["port"], "requests": status["requests"],
            "queued": status["queued"], "auth_failures": status["auth_failures"], "audit": status["audit"],
            "token_hint": _server.token[:4] + "…", "connection_file": str(default_connection_file())}


def pump_now() -> int:
    """Run queued jobs immediately (scripts that keep Blender's main thread busy call this in a loop)."""
    return _server.pump() if _server is not None else 0
