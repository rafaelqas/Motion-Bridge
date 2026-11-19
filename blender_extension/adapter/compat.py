"""Version-sensitive Blender API access, isolated in one module.

MotionBridge only uses the layered/slotted Action API (introduced in Blender 4.4; the
legacy ``Action.fcurves`` proxy was removed in 5.0). Probed on 5.3.0:
``action.slots.new(id_type, name)``, ``action.layers.new(name)``,
``layer.strips.new(type='KEYFRAME')``, ``strip.channelbag(slot, ensure=True)``,
``channelbag.fcurves.new/find/remove(data_path, index, group_name)``.
"""

from __future__ import annotations

import platform
from typing import Iterator

import bpy

LAYER_NAME = "MotionBridge"


def host_info() -> dict[str, str]:
    return {
        "host": "blender",
        "host_version": bpy.app.version_string,
        "platform": f"{platform.system()} {platform.release()}",
        "python": platform.python_version(),
    }


def require_layered_actions() -> None:
    if not hasattr(bpy.types, "ActionSlot"):
        raise RuntimeError(
            f"Blender {bpy.app.version_string} lacks the layered Action API (needs 4.4+); MotionBridge cannot write keys."
        )


def find_slot(action: bpy.types.Action, identifier: str | None) -> bpy.types.ActionSlot | None:
    if not identifier:
        return None
    for slot in action.slots:
        if slot.identifier == identifier:
            return slot
    return None


def ensure_slot(action: bpy.types.Action, obj: bpy.types.Object, identifier: str | None) -> bpy.types.ActionSlot:
    slot = find_slot(action, identifier)
    if slot is None:
        slot = action.slots.new(id_type="OBJECT", name=obj.name)
    return slot


def ensure_channelbag(action: bpy.types.Action, slot: bpy.types.ActionSlot):
    layer = action.layers[0] if len(action.layers) else action.layers.new(LAYER_NAME)
    strip = layer.strips[0] if len(layer.strips) else layer.strips.new(type="KEYFRAME")
    return strip.channelbag(slot, ensure=True)


def channelbag(action: bpy.types.Action, slot: bpy.types.ActionSlot | None):
    if slot is None:
        return None
    for layer in action.layers:
        for strip in layer.strips:
            if getattr(strip, "type", "KEYFRAME") != "KEYFRAME":
                continue
            bag = strip.channelbag(slot)
            if bag is not None:
                return bag
    return None


def iter_slot_fcurves(action: bpy.types.Action, slot: bpy.types.ActionSlot | None) -> Iterator[bpy.types.FCurve]:
    """F-curves that animate the ID assigned to ``slot`` (nothing when the slot is unassigned)."""
    if slot is None:
        return
    for layer in action.layers:
        for strip in layer.strips:
            if getattr(strip, "type", "KEYFRAME") != "KEYFRAME":
                continue
            bag = strip.channelbag(slot)
            if bag is not None:
                yield from bag.fcurves


def action_has_any_fcurves(action: bpy.types.Action) -> bool:
    for layer in action.layers:
        for strip in layer.strips:
            if getattr(strip, "type", "KEYFRAME") != "KEYFRAME":
                continue
            for bag in strip.channelbags:
                if len(bag.fcurves):
                    return True
    return False
