"""Arm layer for grasp_object over an animated body (schema 1.2, arm_mode "layer").

When the arm already has animation that MotionBridge does not own (a body animation), the reach is not
written as keys: that would overwrite the animator's work, and the active Action is evaluated on top of the
NLA anyway. Instead each arm bone gets an *Action* constraint owned by MotionBridge:

* ``MB_reach`` (mix "After Original (Full)"): applies a delta rotation after the bone's own animation,
  ``local = animation @ delta``. The delta is identity at the start and the end of each reach and the
  correction that puts the hand on the object at the grasp;
* the deltas live in one Action owned by MotionBridge (``MB_reach_<armature>``);
* the constraint's evaluation time follows the scene frame through a driver with a simple expression
  (no Python execution needed, so it also works with auto-run scripts disabled).

Idempotent and reversible: ``apply_reach_layers`` first removes every MotionBridge layer of the armature.
"""

from __future__ import annotations

import math
from typing import Any, Sequence

import bpy

from ..vendor_core.motionbridge_core.models import FCurveSpec, escape_identifier
from .animation_writer import OWNED_FLAG, _write_keys
from .rig_inspector import armature_object

CONSTRAINT = "MB_reach"
CHARACTER_PROP = "motionbridge_character"


def _action_name(obj: bpy.types.Object) -> str:
    return f"MB_reach_{obj.name}"[:63]


def _eval_path(bone: str) -> str:
    return f'pose.bones["{escape_identifier(bone)}"].constraints["{CONSTRAINT}"].eval_time'


def layered_bones(obj: bpy.types.Object) -> list[str]:
    return [pb.name for pb in obj.pose.bones if pb.constraints.get(CONSTRAINT) is not None]


def set_muted(obj: bpy.types.Object, muted: bool) -> list[str]:
    """Mute/unmute the layer (the solver reads and poses the arm without it). Returns the bones touched."""
    names = []
    for pb in obj.pose.bones:
        con = pb.constraints.get(CONSTRAINT)
        if con is not None and con.mute != muted:
            con.mute = muted
            names.append(pb.name)
    return names


def held_delta(obj: bpy.types.Object, bone: str, frame: float):
    """The layer's delta of a bone at a frame (Quaternion, Vector): what earlier operations add to its own
    animation there (identity without a layer). An operation that continues from a walk's hold (schema 1.17) writes
    this where it changes nothing, instead of identity."""
    from mathutils import Euler, Quaternion, Vector
    pb = obj.pose.bones[bone]
    con = pb.constraints.get(CONSTRAINT)
    q, loc = Quaternion(), Vector()
    if con is None or con.action is None:
        return q, loc
    path = f'pose.bones["{escape_identifier(bone)}"]'
    curves = {}
    for layer in con.action.layers:
        for strip in layer.strips:
            for bag in strip.channelbags:
                for fc in bag.fcurves:
                    if fc.data_path.startswith(path + "."):
                        curves[(fc.data_path[len(path) + 1:], fc.array_index)] = fc
    if ("rotation_quaternion", 0) in curves:
        q = Quaternion([curves[("rotation_quaternion", i)].evaluate(frame) if ("rotation_quaternion", i) in curves
                        else (1.0 if i == 0 else 0.0) for i in range(4)]).normalized()
    elif ("rotation_euler", 0) in curves:
        q = Euler([curves[("rotation_euler", i)].evaluate(frame) if ("rotation_euler", i) in curves else 0.0
                   for i in range(3)], pb.rotation_mode if pb.rotation_mode in ("XYZ", "XZY", "YXZ", "YZX", "ZXY", "ZYX")
                  else "XYZ").to_quaternion()
    if ("location", 0) in curves:
        loc = Vector([curves[("location", i)].evaluate(frame) if ("location", i) in curves else 0.0 for i in range(3)])
    return q, loc


def remove_layers(obj: bpy.types.Object) -> list[dict[str, Any]]:
    artifacts: list[dict[str, Any]] = []
    for pb in obj.pose.bones:
        con = pb.constraints.get(CONSTRAINT)
        if con is None:
            continue
        try:
            obj.driver_remove(_eval_path(pb.name))
        except TypeError:
            pass
        pb.constraints.remove(con)
        artifacts.append({"type": "constraint", "name": f"{pb.name}:{CONSTRAINT}", "owned": True, "removed": True})
    action = bpy.data.actions.get(_action_name(obj))
    if action is not None and action.get(OWNED_FLAG) and action.get(CHARACTER_PROP) == obj.name:
        bpy.data.actions.remove(action)
        artifacts.append({"type": "action", "name": _action_name(obj), "owned": True, "removed": True})
    return artifacts


def apply_reach_layers(character_id: str, records: Sequence[dict[str, Any]],
                       fcurves: Sequence[FCurveSpec]) -> list[dict[str, Any]]:
    obj = armature_object(character_id)
    artifacts = remove_layers(obj)
    if not records or not fcurves:
        return artifacts
    action = bpy.data.actions.new(_action_name(obj))
    action[OWNED_FLAG] = True
    action[CHARACTER_PROP] = obj.name
    action.use_fake_user = False
    slot = action.slots.new(id_type="OBJECT", name=obj.name)
    strip = action.layers.new("MB_reach").strips.new(type="KEYFRAME")
    bag = strip.channelbag(slot, ensure=True)
    frames = []
    for spec in fcurves:
        fc = bag.fcurves.new(spec.data_path, index=spec.index)
        _write_keys(fc, spec.keys)
        frames.extend(k.frame for k in spec.keys)
    start, end = int(math.floor(min(frames))), int(math.ceil(max(frames)))
    if end <= start:
        end = start + 1
    expression = f"min(1.0, max(0.0, (frame - {start}.0) / {float(end - start)!r}))"
    bones = sorted({r_bone for rec in records for r_bone in rec["chain"]})
    for name in bones:
        pb = obj.pose.bones.get(name)
        if pb is None:
            continue
        con = pb.constraints.new("ACTION")
        con.name = CONSTRAINT
        con.action = action
        con.action_slot = slot
        con.use_bone_object_action = False
        con.use_eval_time = True
        con.frame_start, con.frame_end = start, end
        con.mix_mode = "AFTER_FULL"
        driver = obj.driver_add(_eval_path(name)).driver
        driver.type = "SCRIPTED"
        driver.expression = expression
        artifacts.append({"type": "constraint", "name": f"{name}:{CONSTRAINT}", "owned": True,
                          "frames": [start, end], "mix_mode": "AFTER_FULL"})
    artifacts.append({"type": "action", "name": action.name, "owned": True, "fcurves": len(fcurves),
                      "purpose": "arm_layer"})
    return artifacts


def _local_rotation(pb: bpy.types.PoseBone):
    """Local rotation of a pose bone after constraints (what the viewer sees), relative to its rest pose."""
    bone = pb.bone
    if pb.parent is not None:
        local = (bone.parent.matrix_local.inverted() @ bone.matrix_local).inverted() @ pb.parent.matrix.inverted() @ pb.matrix
    else:
        local = bone.matrix_local.inverted() @ pb.matrix
    return local.to_3x3().normalized().to_quaternion()


def sample_layered(character_id: str, bones: Sequence[str], frames: Sequence[float]) -> dict[str, list[dict[str, Any]]]:
    obj = armature_object(character_id)
    scene = bpy.context.scene
    saved = scene.frame_current
    out: dict[str, list[dict[str, Any]]] = {b: [] for b in bones if b in obj.pose.bones}
    try:
        for frame in frames:
            scene.frame_set(int(math.floor(frame)), subframe=frame - math.floor(frame))
            for name in out:
                pb = obj.pose.bones[name]
                mode = pb.rotation_mode
                base = (list(pb.rotation_quaternion) if mode == "QUATERNION" else
                        list(pb.rotation_axis_angle) if mode == "AXIS_ANGLE" else list(pb.rotation_euler))
                out[name].append({"base": base, "effective": list(_local_rotation(pb))})
    finally:
        scene.frame_set(saved)
    return out
