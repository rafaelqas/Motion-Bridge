"""Public in-Blender entry point: ``execute(command) -> response``.

Usage from Blender's Python (scripts, agents that drive Blender, tests)::

    import importlib, bpy
    name = next(k for k in bpy.context.preferences.addons.keys() if k.endswith(".motionbridge"))
    mb = importlib.import_module(name + ".api")
    response = mb.execute({"schema_version": "1.0", "command_id": "c1",
                           "operation": "get_capabilities", "payload": {}})

Commands are JSON data validated against schemas/command_v1.schema.json; nothing in them
is ever evaluated as code. Must be called on Blender's main thread.
"""

from __future__ import annotations

import json
import threading
from typing import Any

from .adapter import preview_state
from .adapter.backend import BlenderBackend
from .vendor_core.motionbridge_core import Engine
from .vendor_core.motionbridge_core.errors import MBError
from .vendor_core.motionbridge_core.schema import parse_json_strict
from .vendor_core.motionbridge_core.version import ENGINE_VERSION, SCHEMA_VERSION

_PACKAGE = __package__
_engine: Engine | None = None


def engine() -> Engine:
    global _engine
    if _engine is None:
        _engine = Engine(BlenderBackend(_PACKAGE))
    return _engine


def execute(command: Any) -> dict[str, Any]:
    if threading.current_thread() is not threading.main_thread():
        return {
            "schema_version": SCHEMA_VERSION,
            "command_id": command.get("command_id") if isinstance(command, dict) else None,
            "operation": command.get("operation") if isinstance(command, dict) else None,
            "operation_id": None,
            "status": "error",
            "engine_version": ENGINE_VERSION,
            "dry_run": False,
            "error": {
                "code": "BLENDER_CONTEXT_UNAVAILABLE",
                "message": "MotionBridge must be called from Blender's main thread (use bpy.app.timers to hop threads).",
                "details": {"thread": threading.current_thread().name},
                "retryable": True,
            },
            "warnings": [],
            "artifacts": [],
        }
    return engine().execute(command)


def execute_json(text: str | bytes) -> str:
    import json

    return json.dumps(execute(text), ensure_ascii=False, sort_keys=True)


PLAN_PLACEHOLDER = "${plan_id}"


def _substitute(value: Any, plan_id: str) -> Any:
    if isinstance(value, str):
        return plan_id if value == PLAN_PLACEHOLDER else value
    if isinstance(value, list):
        return [_substitute(v, plan_id) for v in value]
    if isinstance(value, dict):
        return {k: _substitute(v, plan_id) for k, v in value.items()}
    return value


def _plan_id_of(response: dict[str, Any]) -> str | None:
    data = response.get("data") or {}
    if isinstance(data.get("plan_id"), str):
        return data["plan_id"]
    plan = data.get("plan")
    if isinstance(plan, dict) and isinstance(plan.get("plan_id"), str):
        return plan["plan_id"]
    return None


def execute_batch(commands: list[Any]) -> list[dict[str, Any]]:
    """Run commands in order. The literal string "${plan_id}" is replaced by the most recent
    plan_id returned (plain string substitution; nothing is evaluated)."""
    responses = []
    last_plan: str | None = None
    for command in commands:
        if last_plan is not None:
            command = _substitute(command, last_plan)
        response = execute(command)
        responses.append(response)
        last_plan = _plan_id_of(response) or last_plan
    return responses


MAX_BATCH_BYTES = 1024 * 1024


def execute_batch_text(text: str) -> list[dict[str, Any]]:
    """Run a JSON object, a JSON array of objects, or JSON Lines, always via the strict parser
    (NaN/Infinity, duplicate keys, oversize and deep nesting are rejected with INVALID_SCHEMA)."""
    stripped = text.strip()
    if not stripped:
        return []
    try:
        parsed = parse_json_strict(stripped, MAX_BATCH_BYTES)
    except MBError as err:
        if err.details.get("reason") != "malformed_json" or stripped.startswith("["):
            return [execute(stripped)]  # structured error for the whole input
        lines = [line for line in stripped.splitlines() if line.strip()]
        responses = []
        last_plan: str | None = None
        for line in lines:  # JSON Lines: each line goes through the strict parser
            try:
                command: Any = parse_json_strict(line)
            except MBError:
                command = line
            if last_plan is not None and not isinstance(command, str):
                command = _substitute(command, last_plan)
            response = execute(command)
            responses.append(response)
            last_plan = _plan_id_of(response) or last_plan
        return responses
    return execute_batch(parsed if isinstance(parsed, list) else [parsed])


def _hooks() -> dict[str, Any]:
    return {
        "save_pre": lambda: engine().suspend_previews(),
        "save_post": lambda: engine().resume_previews(),
        "load_pre": lambda: engine().reset_for_new_file(),
    }


def startup() -> None:
    preview_state.register_handlers(_hooks())


def _bridge_executor(method: str, params: dict[str, Any]) -> Any:
    if method == "execute":
        return execute(params.get("command"))
    if method == "execute_batch":
        commands = params.get("commands")
        if not isinstance(commands, list) or len(commands) > 256:
            raise MBError("INVALID_PARAMETER", "execute_batch needs a list of at most 256 commands.", {"field": "commands"})
        return execute_batch(commands)
    raise MBError("INVALID_PARAMETER", f"Unknown bridge method {method!r}.", {"method": method})


def start_bridge(port: int = 0) -> dict[str, Any]:
    """Open the local agent bridge (127.0.0.1, random token). Off by default; see adapter/bridge_host.py."""
    from .adapter import bridge_host

    return bridge_host.start(_bridge_executor, _PACKAGE, port)


def stop_bridge() -> None:
    from .adapter import bridge_host

    bridge_host.stop()


def bridge_info() -> dict[str, Any]:
    from .adapter import bridge_host

    return bridge_host.info()


def shutdown() -> None:
    global _engine
    stop_bridge()
    if _engine is not None:
        _engine.shutdown()
    preview_state.unregister_handlers()
    _engine = None
