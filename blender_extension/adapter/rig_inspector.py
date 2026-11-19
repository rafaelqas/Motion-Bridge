"""Read-only access to armatures: listing and rest-pose snapshots (``RigData``)."""

from __future__ import annotations

from typing import Any

import bpy

from ..vendor_core.motionbridge_core.errors import MBError
from ..vendor_core.motionbridge_core.models import BoneInfo, RigData


def armature_object(character_id: str) -> bpy.types.Object:
    obj = bpy.data.objects.get(character_id)
    if obj is None or obj.type != "ARMATURE":
        available = sorted(o.name for o in bpy.data.objects if o.type == "ARMATURE")[:50]
        raise MBError("CHARACTER_NOT_FOUND", f"No armature object named {character_id!r}.",
                      {"character_id": character_id, "available": available})
    return obj


def _editable(obj: bpy.types.Object) -> bool:
    return bool(getattr(obj, "is_editable", True)) and obj.library is None


def list_characters() -> list[dict[str, Any]]:
    scene = bpy.context.scene
    out = []
    for obj in sorted((o for o in scene.objects if o.type == "ARMATURE"), key=lambda o: o.name):
        try:
            selected = obj.select_get()
        except RuntimeError:
            selected = False
        ad = obj.animation_data
        out.append({
            "character_id": obj.name,
            "selected": bool(selected),
            "active": bpy.context.view_layer.objects.active == obj,
            "bone_count": len(obj.data.bones),
            "editable": _editable(obj),
            "active_action": ad.action.name if ad and ad.action else None,
            "nla_tracks": len(ad.nla_tracks) if ad else 0,
        })
    return out


_POSE_PROPS = ("rotation_quaternion", "rotation_euler", "rotation_axis_angle", "location", "scale")


def _driven_properties(obj: bpy.types.Object) -> dict[str, set[str]]:
    """bone name -> pose properties that a driver writes (keys on them would be overridden)."""
    out: dict[str, set[str]] = {}
    ad = obj.animation_data
    if ad is None:
        return out
    for fcurve in ad.drivers:
        path = fcurve.data_path
        if not path.startswith('pose.bones["'):
            continue
        try:
            name = path[len('pose.bones["'):path.index('"]')]
        except ValueError:
            continue
        prop = path.rsplit(".", 1)[-1]
        if prop in _POSE_PROPS:
            out.setdefault(name.replace('\\"', '"').replace("\\\\", "\\"), set()).add(prop)
    return out


def _visible(bone: bpy.types.Bone) -> bool:
    if bone.hide:
        return False
    collections = list(getattr(bone, "collections", ()))
    if not collections:
        return True
    return any(getattr(c, "is_visible_effectively", c.is_visible) for c in collections)


def read_rig(character_id: str) -> RigData:
    obj = armature_object(character_id)
    bones = obj.data.bones
    pose_bones = obj.pose.bones
    driven = _driven_properties(obj)
    order: list[str] = []

    def walk(bone: bpy.types.Bone) -> None:
        order.append(bone.name)
        for child in sorted(bone.children, key=lambda b: b.name):
            walk(child)

    for root in sorted((b for b in bones if b.parent is None), key=lambda b: b.name):
        walk(root)

    infos = []
    for name in order:
        bone = bones[name]
        pb = pose_bones.get(name)
        infos.append(BoneInfo(
            name=name,
            parent=bone.parent.name if bone.parent else None,
            children=tuple(sorted(c.name for c in bone.children)),
            head=tuple(float(v) for v in bone.head_local),
            tail=tuple(float(v) for v in bone.tail_local),
            length=float(bone.length),
            matrix_local=tuple(tuple(float(x) for x in row) for row in bone.matrix_local),
            rotation_mode=pb.rotation_mode if pb else "QUATERNION",
            use_deform=bool(bone.use_deform),
            use_connect=bool(bone.use_connect),
            constraints=tuple(c.type for c in pb.constraints if not c.mute) if pb else (),
            lock_rotation=tuple(bool(v) for v in pb.lock_rotation) if pb else (False, False, False),
            lock_rotation_w=bool(pb.lock_rotation_w) if pb else False,
            custom_shape=bool(pb is not None and pb.custom_shape is not None),
            driven=tuple(sorted(driven.get(name, ()))),
            visible=_visible(bone),
        ))
    return RigData(
        character_id=obj.name,
        bones=tuple(infos),
        object_scale=tuple(float(v) for v in obj.scale),
        unit_scale=float(bpy.context.scene.unit_settings.scale_length),
        editable=_editable(obj),
    )
