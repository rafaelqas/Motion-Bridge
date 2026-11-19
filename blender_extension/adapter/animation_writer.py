"""Owned Action management: write/read/clear MotionBridge keys without touching foreign data.

Ownership model (plan section 7.3): one Action per character, named ``MB_<object>``, tagged
with ID properties (``motionbridge_owned``, ``motionbridge_character``, ``motionbridge_state``).
Only the F-curves listed in the state's ``owned_channels`` are ever modified or removed;
F-curves a human adds to the same Action are preserved. Foreign Actions are only read.
"""

from __future__ import annotations

import json
import logging
import math
from typing import Any, Sequence

import bpy

from ..vendor_core.motionbridge_core.errors import MBError
from ..vendor_core.motionbridge_core.models import FCurveSpec, KeySpec, escape_identifier
from . import compat
from .rig_inspector import armature_object

log = logging.getLogger("motionbridge")

OWNED_FLAG = "motionbridge_owned"
CHARACTER_PROP = "motionbridge_character"
STATE_PROP = "motionbridge_state"
SLOT_PROP = "motionbridge_slot"
TRACK_PREFIX = "MB_"
TRACK_NAME = "MB_hands"


def is_owned(action: bpy.types.Action | None) -> bool:
    return bool(action is not None and action.get(OWNED_FLAG))


def find_owned(obj: bpy.types.Object) -> tuple[bpy.types.Action | None, str | None]:
    ad = obj.animation_data
    if ad is not None:
        if is_owned(ad.action):
            return ad.action, "active_action"
        for track in ad.nla_tracks:
            if not track.name.startswith(TRACK_PREFIX):
                continue
            for strip in track.strips:
                if is_owned(strip.action):
                    return strip.action, "nla"
    for action in bpy.data.actions:
        if is_owned(action) and action.get(CHARACTER_PROP) == obj.name:
            return action, "unassigned"
    return None, None


def _load_state(action: bpy.types.Action) -> dict[str, Any] | None:
    raw = action.get(STATE_PROP)
    if not raw:
        return None
    try:
        state = json.loads(str(raw))
    except ValueError:
        log.warning("MotionBridge state on %s is not valid JSON; ignoring it", action.name)
        return None
    return state if isinstance(state, dict) else None


def read_state(character_id: str) -> dict[str, Any] | None:
    action, _placement = find_owned(armature_object(character_id))
    return _load_state(action) if action is not None else None


def store_state(character_id: str, state: dict[str, Any]) -> None:
    action, _placement = find_owned(armature_object(character_id))
    if action is None:
        raise MBError("INTERNAL_ERROR", "Owned Action disappeared before its state could be stored.", {"character_id": character_id})
    action[STATE_PROP] = json.dumps(state, sort_keys=True, separators=(",", ":"))


def _owned_bag(obj: bpy.types.Object):
    action, _placement = find_owned(obj)
    if action is None:
        return None, None, None
    slot = compat.find_slot(action, action.get(SLOT_PROP))
    return action, slot, compat.channelbag(action, slot)


def _key_from_point(kp: bpy.types.Keyframe) -> KeySpec:
    return KeySpec(
        frame=float(kp.co[0]),
        value=float(kp.co[1]),
        interpolation=kp.interpolation,
        easing=kp.easing,
        handle_left=(float(kp.handle_left[0]), float(kp.handle_left[1])) if kp.handle_left_type == "FREE" else None,
        handle_right=(float(kp.handle_right[0]), float(kp.handle_right[1])) if kp.handle_right_type == "FREE" else None,
    )


def read_owned_fcurves(character_id: str) -> list[FCurveSpec]:
    obj = armature_object(character_id)
    action, _slot, bag = _owned_bag(obj)
    if action is None or bag is None:
        return []
    state = _load_state(action) or {}
    out = []
    for data_path, index in state.get("owned_channels", []):
        fc = bag.fcurves.find(data_path, index=int(index))
        if fc is None:
            continue
        out.append(FCurveSpec(data_path, int(index), fc.group.name if fc.group else "",
                              [_key_from_point(kp) for kp in fc.keyframe_points]))
    return out


def _write_keys(fc: bpy.types.FCurve, keys: Sequence[KeySpec]) -> None:
    points = fc.keyframe_points
    points.clear()
    points.add(len(keys))
    for kp, key in zip(points, keys):
        kp.co = (key.frame, key.value)
        kp.interpolation = key.interpolation
        kp.easing = key.easing
        kp.type = "KEYFRAME"
        kp.handle_left_type = "FREE" if key.handle_left else "AUTO_CLAMPED"
        kp.handle_right_type = "FREE" if key.handle_right else "AUTO_CLAMPED"
        if key.handle_left:
            kp.handle_left = key.handle_left
        if key.handle_right:
            kp.handle_right = key.handle_right
    fc.update()


def _remove_owned_strips(obj: bpy.types.Object, action: bpy.types.Action) -> None:
    ad = obj.animation_data
    if ad is None:
        return
    for track in list(ad.nla_tracks):
        if not track.name.startswith(TRACK_PREFIX):
            continue
        for strip in list(track.strips):
            if strip.action == action:
                track.strips.remove(strip)
        if len(track.strips) == 0:
            ad.nla_tracks.remove(track)


def _place(obj: bpy.types.Object, action: bpy.types.Action, slot, placement: str) -> list[dict[str, Any]]:
    ad = obj.animation_data or obj.animation_data_create()
    active = ad.action
    active_free = active is None or active == action
    if placement == "active_action" and not active_free:
        raise MBError("INVALID_PARAMETER",
                      "placement 'active_action' is unavailable: the object already has an active Action not owned by MotionBridge.",
                      {"field": "payload.placement", "active_action": active.name, "action": "use placement 'auto' or 'nla'"})
    if placement == "active_action" or (placement == "auto" and active_free):
        _remove_owned_strips(obj, action)
        if ad.action != action:
            ad.action = action
        ad.action_slot = slot
        return [{"type": "action_slot", "name": slot.identifier, "owned": True, "placement": "active_action"}]
    if ad.action == action:
        ad.action = None
    track = next((t for t in ad.nla_tracks if t.name == TRACK_NAME), None)
    if track is None:
        track = ad.nla_tracks.new()
        track.name = TRACK_NAME
    for strip in list(track.strips):
        if strip.action == action:
            track.strips.remove(strip)
    try:
        strip = track.strips.new(f"MB_{obj.name}"[:60], int(action.frame_start), action)
    except RuntimeError as exc:
        raise MBError("CHANNEL_CONFLICT", f"Could not add the MotionBridge strip to NLA track {TRACK_NAME!r}: {exc}",
                      {"track": TRACK_NAME, "action": "clear foreign strips from the MB_ track"}) from exc
    if strip.action_slot != slot:
        strip.action_slot = slot
    strip.extrapolation = "HOLD"
    strip.blend_type = "REPLACE"
    return [
        {"type": "nla_track", "name": track.name, "owned": True, "placement": "nla"},
        {"type": "nla_strip", "name": strip.name, "owned": True, "placement": "nla",
         "frame_start": float(strip.frame_start), "frame_end": float(strip.frame_end)},
    ]


def write_owned_animation(character_id: str, fcurves: Sequence[FCurveSpec], state: dict[str, Any], placement: str) -> list[dict[str, Any]]:
    compat.require_layered_actions()
    obj = armature_object(character_id)
    if not getattr(obj, "is_editable", True) or obj.library is not None:
        raise MBError("UNSUPPORTED_RIG", f"{obj.name!r} is linked or not editable; keys cannot be written.",
                      {"reason": "not_editable", "action": "make the object local or use a library override"})
    action, _where = find_owned(obj)
    previous = _load_state(action) if action is not None else None
    created = action is None
    if action is None:
        action = bpy.data.actions.new(f"MB_{obj.name}"[:60])
        action[OWNED_FLAG] = True
        action.use_fake_user = True
    action[CHARACTER_PROP] = obj.name
    slot = compat.ensure_slot(action, obj, action.get(SLOT_PROP))
    action[SLOT_PROP] = slot.identifier
    bag = compat.ensure_channelbag(action, slot)

    wanted = {(fc.data_path, fc.index) for fc in fcurves}
    for data_path, index in (previous or {}).get("owned_channels", []):
        if (data_path, int(index)) not in wanted:
            stale = bag.fcurves.find(data_path, index=int(index))
            if stale is not None:
                bag.fcurves.remove(stale)
    for spec in fcurves:
        fc = bag.fcurves.find(spec.data_path, index=spec.index)
        if fc is None:
            fc = bag.fcurves.new(spec.data_path, index=spec.index, group_name=spec.group)
        _write_keys(fc, spec.keys)

    frames = [k.frame for spec in fcurves for k in spec.keys]
    lo = math.floor(min(frames)) if frames else 0
    hi = math.ceil(max(frames)) if frames else 1
    action.use_frame_range = True
    action.frame_start = lo
    action.frame_end = max(hi, lo + 1)
    action[STATE_PROP] = json.dumps(state, sort_keys=True, separators=(",", ":"))

    placed = _place(obj, action, slot, placement)
    artifacts = [{"type": "action", "name": action.name, "owned": True, "created": created,
                  "slot": slot.identifier, "fcurves": len(fcurves),
                  "placement": placed[0]["placement"]}]
    artifacts.extend(placed)
    return artifacts


def clear_owned_animation(character_id: str) -> list[dict[str, Any]]:
    obj = armature_object(character_id)
    action, _placement = find_owned(obj)
    if action is None:
        return []
    state = _load_state(action) or {}
    slot = compat.find_slot(action, action.get(SLOT_PROP))
    bag = compat.channelbag(action, slot)
    removed = 0
    if bag is not None:
        for data_path, index in state.get("owned_channels", []):
            fc = bag.fcurves.find(data_path, index=int(index))
            if fc is not None:
                bag.fcurves.remove(fc)
                removed += 1
    _remove_owned_strips(obj, action)
    name = action.name
    if compat.action_has_any_fcurves(action):
        # Human keys live in this Action: keep it, but it is no longer MotionBridge data.
        for prop in (OWNED_FLAG, STATE_PROP, SLOT_PROP, CHARACTER_PROP):
            if prop in action:
                del action[prop]
        return [{"type": "action", "name": name, "owned": False, "kept": True, "fcurves_removed": removed}]
    ad = obj.animation_data
    if ad is not None and ad.action == action:
        ad.action = None
    bpy.data.actions.remove(action)
    return [{"type": "action", "name": name, "owned": True, "removed": True, "fcurves_removed": removed}]


def find_foreign_channels(character_id: str, data_paths: set[str]) -> list[dict[str, Any]]:
    obj = armature_object(character_id)
    ad = obj.animation_data
    if ad is None:
        return []
    found: list[dict[str, Any]] = []
    sources = []
    if ad.action is not None and not is_owned(ad.action):
        sources.append(("active_action", ad.action, ad.action_slot, None))
    for track in ad.nla_tracks:
        for strip in track.strips:
            if strip.action is not None and not is_owned(strip.action) and not strip.mute:
                sources.append(("nla", strip.action, strip.action_slot, track.name))
    for source, action, slot, track in sources:
        for fc in compat.iter_slot_fcurves(action, slot):
            if fc.data_path in data_paths and not fc.mute:
                found.append({"source": source, "action": action.name, "nla_track": track,
                              "data_path": fc.data_path, "index": fc.array_index})
    for drv in ad.drivers:
        if drv.data_path in data_paths and not drv.mute:
            found.append({"source": "driver", "action": None, "nla_track": None,
                          "data_path": drv.data_path, "index": drv.array_index})
    return found


def sample_owned(character_id: str, bones: Sequence[str], frames: Sequence[float]) -> dict[str, list[tuple[float, ...]]]:
    obj = armature_object(character_id)
    _action, _slot, bag = _owned_bag(obj)
    if bag is None:
        return {}
    out: dict[str, list[tuple[float, ...]]] = {}
    for bone in bones:
        prefix = f'pose.bones["{escape_identifier(bone)}"].'
        for prop in ("rotation_quaternion", "rotation_euler", "rotation_axis_angle"):
            count = 3 if prop == "rotation_euler" else 4
            curves = [bag.fcurves.find(prefix + prop, index=i) for i in range(count)]
            if all(c is not None for c in curves):
                out[bone] = [tuple(float(c.evaluate(f)) for c in curves) for f in frames]
                break
    return out
