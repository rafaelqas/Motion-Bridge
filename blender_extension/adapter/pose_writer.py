"""Pose bone reads/writes used by previews (snapshot -> apply -> exact restore)."""

from __future__ import annotations

from typing import Any, Sequence

import bpy

from ..vendor_core.motionbridge_core.errors import MBError
from ..vendor_core.motionbridge_core.hands import channels_to_quaternion, quaternion_to_channels
from ..vendor_core.motionbridge_core.models import BoneChannelValues, rotation_property
from .rig_inspector import armature_object

_CHANNELS = ("rotation_quaternion", "rotation_euler", "rotation_axis_angle", "location", "scale")


def read_pose(character_id: str, bones: Sequence[str]) -> dict[str, dict[str, Any]]:
    obj = armature_object(character_id)
    out: dict[str, dict[str, Any]] = {}
    for name in bones:
        pb = obj.pose.bones.get(name)
        if pb is None:
            continue
        entry: dict[str, Any] = {"rotation_mode": pb.rotation_mode}
        for prop in _CHANNELS:
            entry[prop] = [float(v) for v in getattr(pb, prop)]
        out[name] = entry
    return out


def apply_values(obj: bpy.types.Object, values: Sequence[BoneChannelValues]) -> None:
    for item in values:
        pb = obj.pose.bones.get(item.bone)
        if pb is None:
            raise MBError("UNSUPPORTED_RIG", f"Bone {item.bone!r} no longer exists on {obj.name!r}.",
                          {"bone": item.bone, "action": "run_calibration"})
        vals = tuple(item.values)
        if item.rotation_mode == "LOCATION":  # a translation of a layer (move_hips' pelvis)
            pb.location = vals
            continue
        if pb.rotation_mode != item.rotation_mode:
            # The rig changed rotation mode after calibration: convert instead of writing
            # into a channel the pose does not read.
            vals = quaternion_to_channels(channels_to_quaternion(vals, item.rotation_mode), pb.rotation_mode)
        setattr(pb, rotation_property(pb.rotation_mode), vals)


LAYER_CONSTRAINT = "MB_reach"  # see reach_layer.py


def apply_pose(character_id: str, values: Sequence[BoneChannelValues]) -> None:
    obj = armature_object(character_id)
    # A preview shows the full pose of the posed bones: a committed arm layer would add its delta on top.
    for v in values:
        pb = obj.pose.bones.get(v.bone)
        con = pb.constraints.get(LAYER_CONSTRAINT) if pb is not None else None
        if con is not None:
            con.mute = True
    apply_values(obj, values)


def restore_pose(character_id: str, snapshot: dict[str, dict[str, Any]]) -> None:
    obj = bpy.data.objects.get(character_id)
    if obj is None or obj.type != "ARMATURE":
        return  # object deleted meanwhile: nothing left to restore
    for name, entry in snapshot.items():
        pb = obj.pose.bones.get(name)
        if pb is None:
            continue
        pb.rotation_mode = entry["rotation_mode"]
        for prop in _CHANNELS:
            if prop in entry:
                setattr(pb, prop, entry[prop])
        con = pb.constraints.get(LAYER_CONSTRAINT)
        if con is not None:
            con.mute = False


def posed_tail_positions(character_id: str, bones: Sequence[str]) -> dict[str, tuple[float, float, float]]:
    obj = armature_object(character_id)
    bpy.context.view_layer.update()
    return {name: tuple(float(v) for v in obj.pose.bones[name].tail) for name in bones if name in obj.pose.bones}
