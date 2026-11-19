"""Live preview evaluation and file-safety handlers.

* ``frame_change_post``: re-applies live previews for the current frame (scrubbing/playback).
* ``save_pre`` / ``save_post``: previews are restored before saving and re-applied after, so a
  saved ``.blend`` never contains temporary preview poses.
* ``load_pre``: previews are restored and session plans dropped before another file loads.

All handlers are removed on unregister (RF-001).
"""

from __future__ import annotations

import logging
from typing import Callable

import bpy
from bpy.app.handlers import persistent

from .pose_writer import apply_values

log = logging.getLogger("motionbridge")

_LIVE: dict[str, Callable] = {}
_HOOKS: dict[str, Callable[[], None]] = {}


def set_live(character_id: str, evaluator: Callable | None) -> None:
    if evaluator is None:
        _LIVE.pop(character_id, None)
    else:
        _LIVE[character_id] = evaluator


def live_count() -> int:
    return len(_LIVE)


def _hook(name: str) -> None:
    fn = _HOOKS.get(name)
    if fn is None:
        return
    try:
        fn()
    except Exception:  # noqa: BLE001 - a handler must never break saving/loading
        log.exception("MotionBridge %s hook failed", name)


@persistent
def mb_on_frame_change(scene, _depsgraph=None):
    if not _LIVE:
        return
    frame = scene.frame_current + scene.frame_subframe
    for character_id, evaluator in list(_LIVE.items()):
        obj = bpy.data.objects.get(character_id)
        if obj is None:
            _LIVE.pop(character_id, None)
            continue
        try:
            apply_values(obj, evaluator(frame))
        except Exception:  # noqa: BLE001
            log.exception("MotionBridge live preview for %s failed; preview evaluation stopped", character_id)
            _LIVE.pop(character_id, None)


@persistent
def mb_on_save_pre(*_args):
    _hook("save_pre")


@persistent
def mb_on_save_post(*_args):
    _hook("save_post")


@persistent
def mb_on_load_pre(*_args):
    _hook("load_pre")


_HANDLERS = (
    ("frame_change_post", mb_on_frame_change),
    ("save_pre", mb_on_save_pre),
    ("save_post", mb_on_save_post),
    ("load_pre", mb_on_load_pre),
)


def _purge(handler_list, name: str) -> None:
    for fn in list(handler_list):
        if getattr(fn, "__name__", "") == name and getattr(fn, "__module__", "").endswith("adapter.preview_state"):
            handler_list.remove(fn)


def register_handlers(hooks: dict[str, Callable[[], None]]) -> None:
    _HOOKS.clear()
    _HOOKS.update(hooks)
    for list_name, fn in _HANDLERS:
        handler_list = getattr(bpy.app.handlers, list_name)
        _purge(handler_list, fn.__name__)  # stale copies from an earlier load of the module
        handler_list.append(fn)


def unregister_handlers() -> None:
    for list_name, fn in _HANDLERS:
        _purge(getattr(bpy.app.handlers, list_name), fn.__name__)
    _LIVE.clear()
    _HOOKS.clear()


def registered_handler_count() -> int:
    total = 0
    for list_name, fn in _HANDLERS:
        total += sum(1 for h in getattr(bpy.app.handlers, list_name) if getattr(h, "__name__", "") == fn.__name__)
    return total
