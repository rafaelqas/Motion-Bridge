"""Hosts the agent bridge inside Blender: starts/stops the loopback server and pumps its jobs on the
main thread with a persistent ``bpy.app.timers`` function (M4, plan section 14.3).

Off by default: only a person (button in the Agent Bridge panel) or a script running inside Blender
can start it. Stopping the bridge, disabling the extension or quitting Blender closes the socket
and removes the connection file.
"""

from __future__ import annotations

import importlib
from typing import Any, Callable

import bpy

from ..vendor_core.motionbridge_core.bridge import (
    BridgeServer,
    default_connection_file,
    write_connection_file,
)
from ..vendor_core.motionbridge_core.errors import MBError
from ..vendor_core.motionbridge_core.version import PLUGIN_VERSION, SCHEMA_VERSION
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


def _run(operation: str, payload: dict, **envelope) -> dict:
    assert _executor is not None
    command = {"schema_version": SCHEMA_VERSION, "command_id": f"bridge-capture-{operation}", "operation": operation,
               "payload": payload, **envelope}
    return _executor("execute", {"command": command})


def _active_preview(character_id: str) -> dict | None:
    api = importlib.import_module(_package + ".api")
    return next((p for p in api.engine().active_previews() if p["character_id"] == character_id), None)


def _capture_plan(params: dict) -> dict:
    """Show an uncommitted plan at one time, render it and restore the pose: one call for the agent."""
    if not isinstance(params.get("seconds"), (int, float)) or "frame" in params:
        raise MBError("INVALID_PARAMETER", "capture with plan_id needs seconds (and no frame).",
                      {"field": "seconds", "action": "pass seconds: the plan time to show"})
    # The scene goes to that time first, so the body, the props and an animated arm under a layered reach are
    # shown as they are then (not only the previewed bones over the current frame).
    scene = bpy.context.scene
    saved_frame = scene.frame_current
    frame = scene.frame_start + float(params["seconds"]) * scene.render.fps / scene.render.fps_base
    scene.frame_set(int(frame // 1), subframe=frame - frame // 1)
    resp = _run("preview_animation", {"plan_id": params["plan_id"], "time_seconds": float(params["seconds"])})
    if resp["status"] != "ok":
        scene.frame_set(saved_frame)
        err = resp["error"]
        raise MBError(err["code"], err["message"], err.get("details", {}), retryable=err.get("retryable", False))
    preview = resp["data"]
    replaced = [w["details"].get("replaced_preview_id") for w in resp.get("warnings", []) if w["code"] == "PREVIEW_REPLACED"]
    try:
        shot = capture.capture({k: v for k, v in params.items() if k not in ("plan_id", "seconds", "frame")}, _package)
    finally:
        _run("cancel_preview", {"preview_id": preview["preview_id"]})
        scene.frame_set(saved_frame)
    shot.update(frame=preview["time_frame"], source={"type": "plan", "plan_id": params["plan_id"],
                                                     "time_seconds": preview["time_seconds"], "restored": True})
    if replaced:
        shot["replaced_preview_id"] = replaced[0]
    return shot


def _capture(params: dict) -> dict:
    if params.get("plan_id"):
        return _capture_plan(params)
    character_id = params.get("character_id")
    preview = _active_preview(character_id) if isinstance(character_id, str) else None
    if preview is not None:
        if "frame" in params or "seconds" in params:
            # Changing the frame re-evaluates the animation over the preview pose: the image would mix both.
            raise MBError("INVALID_PARAMETER", f"Preview {preview['preview_id']} is active on {character_id!r}; a "
                          "frame/seconds capture would mix it with the timeline.",
                          {"preview_id": preview["preview_id"],
                           "action": "omit frame/seconds to capture the preview, pass plan_id + seconds, or cancel_preview"})
        shot = capture.capture(params, _package)
        shot["frame"] = None
        shot["source"] = {"type": "preview", "preview_id": preview["preview_id"]}
        return shot
    shot = capture.capture(params, _package)
    shot["source"] = {"type": "scene"}
    return shot


def _execute(method: str, params: dict) -> Any:
    assert _executor is not None
    if method == "capture":
        return _capture(params)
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
