"""Object attachment for grasp_object: from the grasp frame on, the object follows the hand bone.

Reversible by design. The object's original parenting is stored on the object (custom property) and
replaced by two Child Of constraints owned by MotionBridge:

* ``MB_attach_from``: the original parent (bone or object), so before the grasp nothing changes;
* ``MB_attach_hand``: the hand bone, with its inverse taken at the grasp frame, so there is no jump.

Their influences switch at the grasp frame (constant keys) in a small Action owned by MotionBridge.
Removing the grasp (or attaching again) restores the parent, the matrices and the Action.
"""

from __future__ import annotations

import json
from typing import Any, Sequence

import bpy
from mathutils import Matrix

from ..vendor_core.motionbridge_core.errors import MBError
from .rig_inspector import armature_object

PROP = "motionbridge_attach"
FROM, HAND = "MB_attach_from", "MB_attach_hand"
OWNED = "motionbridge_owned"


def _m(matrix: Matrix) -> list[list[float]]:
    return [list(row) for row in matrix]


def _frame(seconds: float) -> float:
    scene = bpy.context.scene
    return scene.frame_start + seconds * scene.render.fps / scene.render.fps_base


def _set_frame(frame: float) -> None:
    whole = int(frame // 1)
    bpy.context.scene.frame_set(whole, subframe=frame - whole)


def attached_objects(character_id: str) -> list[bpy.types.Object]:
    out = []
    for obj in bpy.data.objects:
        raw = obj.get(PROP)
        if raw:
            try:
                if json.loads(raw).get("character_id") == character_id:
                    out.append(obj)
            except ValueError:
                continue
    return out


def restore(obj: bpy.types.Object) -> dict[str, Any]:
    info = json.loads(obj[PROP])
    for name in (HAND, FROM):
        con = obj.constraints.get(name)
        if con is not None:
            obj.constraints.remove(con)
    ad = obj.animation_data
    if ad is not None and ad.action is not None and ad.action.get(OWNED):
        action = ad.action
        ad.action = None
        if action.users == 0:
            bpy.data.actions.remove(action)
    original = info["original"]
    parent = bpy.data.objects.get(original["parent"]) if original["parent"] else None
    obj.parent = parent
    if parent is not None:
        obj.parent_type = original["parent_type"]
        if original["parent_type"] == "BONE":
            obj.parent_bone = original["parent_bone"]
    obj.matrix_parent_inverse = Matrix(original["matrix_parent_inverse"])
    obj.matrix_basis = Matrix(original["matrix_basis"])
    del obj[PROP]
    return {"type": "constraint", "name": f"{obj.name}:{HAND}", "owned": True, "removed": True}


def _key(obj: bpy.types.Object, constraint: str, frame: float, value: float) -> None:
    obj.constraints[constraint].influence = value
    obj.keyframe_insert(data_path=f'constraints["{constraint}"].influence', frame=frame)


def attach(character_id: str, spec: dict[str, Any]) -> list[dict[str, Any]]:
    arm = armature_object(character_id)
    obj = bpy.data.objects.get(spec["object"])
    if obj is None:
        raise MBError("INVALID_PARAMETER", f"No object named {spec['object']!r} to attach.",
                      {"field": "payload.object", "reason": "object_not_found"})
    ad = obj.animation_data
    if ad is not None and ((ad.action is not None and not ad.action.get(OWNED)) or len(ad.nla_tracks)):
        raise MBError("CHANNEL_CONFLICT", f"{obj.name!r} already has its own animation; MotionBridge will not change it.",
                      {"object": obj.name, "action": "attach: false, or move that animation off the object"})
    if obj.constraints:
        raise MBError("CHANNEL_CONFLICT", f"{obj.name!r} already has constraints; MotionBridge will not stack on them.",
                      {"object": obj.name, "constraints": [c.name for c in obj.constraints][:10],
                       "action": "attach: false, or remove those constraints"})
    scene = bpy.context.scene
    saved_frame = scene.frame_current
    grasp_frame = _frame(float(spec["seconds"]))
    original = {"parent": obj.parent.name if obj.parent else None, "parent_type": obj.parent_type,
                "parent_bone": obj.parent_bone, "matrix_parent_inverse": _m(obj.matrix_parent_inverse),
                "matrix_basis": _m(obj.matrix_basis)}
    try:
        # world placement under the original parenting, at a reference frame and at the grasp frame
        _set_frame(scene.frame_start)
        world_ref = obj.matrix_world.copy()
        parent = obj.parent
        parent_ref = None
        if parent is not None:
            parent_ref = (parent.matrix_world @ parent.pose.bones[obj.parent_bone].matrix
                          if obj.parent_type == "BONE" and obj.parent_bone else parent.matrix_world.copy())
        _set_frame(grasp_frame)
        world_grasp = obj.matrix_world.copy()
        hand_grasp = arm.matrix_world @ arm.pose.bones[spec["bone"]].matrix
        obj[PROP] = json.dumps({"character_id": character_id, "bone": spec["bone"], "seconds": spec["seconds"],
                                "original": original})
        obj.parent = None
        obj.matrix_parent_inverse = Matrix.Identity(4)
        obj.matrix_basis = Matrix.Identity(4) if parent is not None else world_ref
        if parent is not None:
            con = obj.constraints.new("CHILD_OF")
            con.name = FROM
            con.target = parent
            if original["parent_type"] == "BONE":
                con.subtarget = original["parent_bone"]
            con.inverse_matrix = parent_ref.inverted() @ world_ref
        hand = obj.constraints.new("CHILD_OF")
        hand.name = HAND
        hand.target = arm
        hand.subtarget = spec["bone"]
        # Under HAND the owner matrix is the basis (identity when FROM is off), so inverse = hand^-1 @ world.
        hand.inverse_matrix = hand_grasp.inverted() @ (world_grasp if parent is not None else
                                                        world_grasp @ obj.matrix_basis.inverted())
        before = grasp_frame - 1.0
        if parent is not None:
            _key(obj, FROM, before, 1.0)
            _key(obj, FROM, grasp_frame, 0.0)
        _key(obj, HAND, before, 0.0)
        _key(obj, HAND, grasp_frame, 1.0)
        action = obj.animation_data.action
        action.name = f"MB_attach_{obj.name}"[:63]
        action[OWNED] = True
        for fc in _fcurves(action):
            for kp in fc.keyframe_points:
                kp.interpolation = "CONSTANT"
    except Exception:
        if obj.get(PROP):
            restore(obj)
        raise
    finally:
        scene.frame_set(saved_frame)
    return [{"type": "constraint", "name": f"{obj.name}:{HAND}", "owned": True, "frame": round(grasp_frame, 4),
             "bone": spec["bone"]}]


def _fcurves(action: bpy.types.Action):
    if hasattr(action, "layers") and action.layers:
        for layer in action.layers:
            for strip in layer.strips:
                for bag in strip.channelbags:
                    yield from bag.fcurves
    else:  # legacy actions
        yield from getattr(action, "fcurves", [])


def apply_attachments(character_id: str, attachments: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Restore every object this character holds, then attach the listed ones (idempotent)."""
    artifacts = [restore(obj) for obj in attached_objects(character_id)]
    for spec in attachments:
        artifacts.extend(attach(character_id, spec))
    return artifacts
