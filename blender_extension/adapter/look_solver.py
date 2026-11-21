"""look_at solver (schema 1.3): aim eyes, head and neck at a target, frame by frame, on the evaluated scene.

At each key time the scene is evaluated as animated (body, the target, even a held object), with only the
MotionBridge layer of the head chain muted (a look is never aimed on top of itself). Then:

* the turn needed to face the target is shared along the chain: each neck bone takes its share, the head
  the rest (``head_share`` of the whole), each bone clamped to its limit; what is left goes to the eyes;
* the eyes aim individually (parallax included), clamped to their limit;
* every bone's turn becomes a *local basis delta* ``D = M^-1 · Rc^-1 · R · Rc · M`` (``M`` its pose rotation,
  ``Rc`` the turn already given to its parents, ``R`` its own turn in armature space), which is what the
  "After Original (Full)" Action constraint of the layer applies on top of the animation.

Each key is then *verified*: the deltas are applied for a moment, the scene is re-evaluated and the gaze
is measured against the target as it is then. A target that moves with the head (a hat still on it, a prop
parented to the head) cannot be looked at: those keys stay neutral and are reported, so the neck is never
twisted for nothing. The aim error left at each key (limits reached) is reported, never hidden.
"""

from __future__ import annotations

import math
from typing import Any

import bpy
from mathutils import Matrix, Quaternion, Vector

from ..vendor_core.motionbridge_core.errors import MBError
from .rig_inspector import armature_object

LAYER = "MB_reach"


def _target_world(scene: bpy.types.Scene, target: dict[str, Any]) -> tuple[Vector, str]:
    if target.get("camera"):
        if scene.camera is None:
            raise MBError("INVALID_PARAMETER", "The scene has no active camera to look at.",
                          {"field": "payload.target.camera"})
        return scene.camera.matrix_world.translation.copy(), f"camera:{scene.camera.name}"
    if target.get("point") is not None:
        return Vector(target["point"]), "point"
    obj = bpy.data.objects.get(target.get("object", ""))
    if obj is None:
        names = sorted(o.name for o in scene.objects)[:50]
        raise MBError("INVALID_PARAMETER", f"No object named {target.get('object')!r} to look at.",
                      {"field": "payload.target.object", "reason": "object_not_found", "available": names})
    bone = target.get("bone")
    if bone:
        if obj.type != "ARMATURE" or bone not in obj.pose.bones:
            raise MBError("INVALID_PARAMETER", f"{obj.name!r} has no bone {bone!r}.", {"field": "payload.target.bone"})
        pb = obj.pose.bones[bone]
        return obj.matrix_world @ ((pb.head + pb.tail) / 2), f"{obj.name}:{bone}"
    if obj.type in {"MESH", "CURVE", "SURFACE", "FONT", "META"}:
        corners = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
        return sum(corners, Vector()) / 8.0, obj.name
    return obj.matrix_world.translation.copy(), obj.name


def _rot(m: Matrix) -> Quaternion:
    return m.to_3x3().normalized().to_quaternion()


def _clamped_swing(current: Vector, goal: Vector, limit_rad: float, fraction: float = 1.0) -> Quaternion:
    swing = current.rotation_difference(goal)
    axis, angle = swing.to_axis_angle()
    angle = min(angle * fraction, limit_rad)
    return Quaternion(axis, angle) if angle > 1e-9 else Quaternion()


def _solve_one(arm: bpy.types.Object, request: dict[str, Any], target_arm: Vector,
               f_local: dict[str, Vector]) -> tuple[dict[str, list[float]], float, dict[str, float]]:
    pbs = arm.pose.bones
    neck, head, eyes = request["neck"], request["head"], request["eyes"]
    limits = request["limits_deg"]
    head_share = min(1.0, max(0.05, float(request["head_share"])))
    body = neck + [head]
    shares = {b: (1.0 - head_share) / len(neck) for b in neck} if neck else {}
    shares[head] = head_share if neck else 1.0
    bone_limit = {b: math.radians(limits["neck"]) / max(len(neck), 1) for b in neck}
    bone_limit[head] = math.radians(limits["head"])
    M = {b: pbs[b].matrix.copy() for b in body + eyes}
    if eyes:
        eye_center = sum((M[e].translation for e in eyes), Vector()) / len(eyes)
    else:
        eye_center = (pbs[head].head + pbs[head].tail) / 2
    total = Matrix.Identity(4)  # rigid motion already applied to everything below the current bone
    deltas: dict[str, list[float]] = {}
    turns: dict[str, float] = {}

    def apply_world(pivot: Vector, r: Quaternion) -> Matrix:
        return Matrix.Translation(pivot) @ r.to_matrix().to_4x4() @ Matrix.Translation(-pivot)

    for i, bone in enumerate(body):
        rc = _rot(total)
        facing = (rc @ _rot(M[head])) @ f_local[head]
        center = total @ eye_center
        goal = target_arm - center
        remaining = sum(shares[b] for b in body[i:])
        r = _clamped_swing(facing, goal, bone_limit[bone], shares[bone] / remaining)
        pivot = total @ M[bone].translation
        mq = _rot(M[bone])
        deltas[bone] = list(mq.inverted() @ rc.inverted() @ r @ rc @ mq)
        turns[bone] = math.degrees(r.angle)
        total = apply_world(pivot, r) @ total
    rc = _rot(total)
    errors = []
    for eye in eyes:
        mq = _rot(M[eye])
        facing = rc @ mq @ f_local[eye]
        pos = total @ M[eye].translation
        goal = target_arm - pos
        r = _clamped_swing(facing, goal, math.radians(limits["eyes"]))
        deltas[eye] = list(mq.inverted() @ rc.inverted() @ r @ rc @ mq)
        turns[eye] = math.degrees(r.angle)
        errors.append(math.degrees((r @ facing).angle(goal)) if goal.length > 1e-9 else 0.0)
    if not eyes:
        facing = (rc @ _rot(M[head])) @ f_local[head]
        goal = target_arm - total @ eye_center
        errors.append(math.degrees(facing.angle(goal)) if goal.length > 1e-9 else 0.0)
    return deltas, max(errors), turns


def _set_rotation(pb: bpy.types.PoseBone, q: Quaternion) -> None:
    if pb.rotation_mode == "QUATERNION":
        pb.rotation_quaternion = q
    elif pb.rotation_mode == "AXIS_ANGLE":
        axis, angle = q.to_axis_angle()
        pb.rotation_axis_angle = (angle, *axis)
    else:
        pb.rotation_euler = q.to_euler(pb.rotation_mode, pb.rotation_euler)


def _basis_q(pb: bpy.types.PoseBone) -> Quaternion:
    if pb.rotation_mode == "QUATERNION":
        # normalized: an animated quaternion is often not unit; Blender normalizes it when it evaluates the pose
        return pb.rotation_quaternion.normalized()
    if pb.rotation_mode == "AXIS_ANGLE":
        a = pb.rotation_axis_angle
        return Quaternion(Vector(a[1:4]), a[0])
    return pb.rotation_euler.to_quaternion()


def _gaze_error(arm, scene, request, f_local) -> tuple[float, Vector]:
    """Measured on the evaluated pose: mean angle between the eyes' (or the face's) direction and the target."""
    world, _label = _target_world(scene, request["target"])
    pbs = arm.pose.bones
    aimers = request["eyes"] or [request["head"]]
    rot = arm.matrix_world.to_3x3().normalized()
    errs = []
    for b in aimers:
        pb = pbs[b]
        facing = (rot @ pb.matrix.to_3x3().normalized()) @ f_local[b]
        origin = arm.matrix_world @ (pb.head if request["eyes"] else (pb.head + pb.tail) / 2)
        goal = world - origin
        errs.append(math.degrees(facing.angle(goal)) if goal.length > 1e-9 else 0.0)
    return sum(errs) / len(errs), world


def _verify(arm, scene, request, f_local, deltas) -> tuple[float, float, float]:
    """Apply the deltas for a moment; return (gaze error after, target displacement, distance to the target)."""
    pbs = arm.pose.bones
    _e0, world0 = _gaze_error(arm, scene, request, f_local)
    saved = {b: (pbs[b].rotation_quaternion.copy(), pbs[b].rotation_euler.copy(), tuple(pbs[b].rotation_axis_angle))
             for b in deltas}
    try:
        for b, q in deltas.items():
            _set_rotation(pbs[b], _basis_q(pbs[b]) @ Quaternion(q))
        bpy.context.view_layer.update()
        err, world1 = _gaze_error(arm, scene, request, f_local)
        head = arm.matrix_world @ pbs[request["head"]].head
    finally:
        for b, (q, e, aa) in saved.items():
            pbs[b].rotation_quaternion, pbs[b].rotation_euler, pbs[b].rotation_axis_angle = q, e, aa
        bpy.context.view_layer.update()
    return err, (world1 - world0).length, (world0 - head).length


def solve(request: dict[str, Any]) -> dict[str, Any]:
    arm = armature_object(request["character_id"])
    scene = bpy.context.scene
    pbs = arm.pose.bones
    chain = request["neck"] + [request["head"]] + request["eyes"]
    missing = [b for b in chain if b not in pbs]
    if missing:
        raise MBError("INVALID_PARAMETER", f"Bones not found: {', '.join(missing)}.", {"bones": missing})
    forward = Vector(request["forward"]).normalized()
    # facing direction of each bone in its own rest frame (the character looks forward in rest pose)
    f_local = {b: (arm.data.bones[b].matrix_local.to_3x3().normalized().inverted() @ forward) for b in chain}
    muted = []
    for b in chain:
        con = pbs[b].constraints.get(LAYER)
        if con is not None and not con.mute:
            con.mute = True
            muted.append(con)
    saved = scene.frame_current
    deltas, errors, label = [], [], ""
    max_turn: dict[str, float] = {}
    follows: list[float] = []
    try:
        for t in request["times"]:
            frame = scene.frame_start + t * scene.render.fps / scene.render.fps_base
            scene.frame_set(int(math.floor(frame)), subframe=frame - math.floor(frame))
            world, label = _target_world(scene, request["target"])
            target_arm = arm.matrix_world.inverted() @ world
            d, _predicted, turns = _solve_one(arm, request, target_arm, f_local)
            err, moved, distance = _verify(arm, scene, request, f_local, d)
            if moved > 0.01 * max(distance, 1e-9):
                # the target moved with the head: it cannot be looked at; keep this key neutral
                d = {b: [1.0, 0.0, 0.0, 0.0] for b in d}
                err, _m, _d = _verify(arm, scene, request, f_local, d)
                follows.append(round(t, 4))
            else:
                for b, a in turns.items():
                    max_turn[b] = max(max_turn.get(b, 0.0), a)
            deltas.append(d)
            errors.append(err)
    finally:
        for con in muted:
            con.mute = False
        scene.frame_set(saved)
    aimed = [e for t, e in zip(request["times"], errors) if round(t, 4) not in follows]
    clamped = sum(1 for e in aimed if e > 1.0)
    return {
        "rotation_modes": {b: pbs[b].rotation_mode for b in chain},
        "deltas": deltas,
        "target_label": label,
        "report": {"max_aim_error_deg": round(max(aimed, default=0.0), 3), "clamped_keys": clamped,
                   "max_turn_deg": {b: round(a, 2) for b, a in max_turn.items()},
                   "target_follows_head_seconds": follows, "target_follows_head_keys": len(follows),
                   "aim_measured_on": "evaluated_pose"},
    }
