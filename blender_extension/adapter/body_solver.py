"""move_torso / body_gesture solvers (schema 1.6), on the evaluated scene.

* ``solve_rotations``: each part is a chain (root first) turned about the character's own axes (forward, left,
  up: from its eyes, and the world's up). The composed turn of a key is shared along the chain (``shares``), each
  bone turning about the same axis, and becomes a local delta ``D = M^-1 · Rc^-1 · R · Rc · M`` after the
  animation (the layer of ADR-010). Verified on the evaluated pose: the top bone of each part must end with the
  requested orientation change.
* ``solve_wave``: the arm is raised beside the head, fingers up and palm forward (palm normal from the hand
  calibration), the hand swinging about the forward axis; solved with the two-bone solver of grasp_object at
  full strength (the engine eases it in and out), verified by the hand's direction.
"""

from __future__ import annotations

import math
from types import SimpleNamespace
from typing import Any

import bpy
from mathutils import Matrix, Quaternion, Vector

from ..vendor_core.motionbridge_core.errors import MBError
from .grasp_solver import _two_bone
from .look_solver import _basis_q, _set_rotation
from .reach_layer import held_delta
from .rig_inspector import armature_object

LAYER = "MB_reach"


def _rot(m: Matrix) -> Quaternion:
    return m.to_3x3().normalized().to_quaternion()


def _axes(arm: bpy.types.Object, forward) -> dict[str, Vector]:
    up = (arm.matrix_world.inverted().to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized()
    fwd = Vector(forward)
    fwd = (fwd - up * fwd.dot(up)).normalized()
    return {"up": up, "forward": fwd, "left": up.cross(fwd)}


def _mute(arm, bones) -> list:
    muted = []
    for b in bones:
        con = arm.pose.bones[b].constraints.get(LAYER)
        if con is not None and not con.mute:
            con.mute = True
            muted.append(con)
    return muted


def solve_rotations(request: dict[str, Any]) -> dict[str, Any]:
    arm = armature_object(request["character_id"])
    scene = bpy.context.scene
    pbs = arm.pose.bones
    parts = request["parts"]
    chain = [b for part in parts for b in part["bones"]]
    missing = [b for b in chain if b not in pbs]
    if missing:
        raise MBError("INVALID_PARAMETER", f"Bones not found: {', '.join(missing)}.", {"bones": missing})
    axes = _axes(arm, request["forward"])
    keep = set(request.get("keep_layer_bones") or ()) & set(chain)  # schema 1.19: turn from the pose they hold
    muted = _mute(arm, [b for b in chain if b not in keep])
    saved = scene.frame_current
    deltas, errors = [], []
    try:
        for k, t in enumerate(request["times"]):
            frame = scene.frame_start + t * scene.render.fps / scene.render.fps_base
            scene.frame_set(int(math.floor(frame)), subframe=frame - math.floor(frame))
            held = {b: held_delta(arm, b, frame)[0] for b in keep}
            d: dict[str, list[float]] = {}
            expected = []
            for part in parts:
                total = Quaternion()
                for comp in part["components"]:
                    total = Quaternion(axes[comp["axis"]], math.radians(comp["angles"][k])) @ total
                axis, angle = total.to_axis_angle()
                rc = Quaternion()
                for bone, share in zip(part["bones"], part["shares"]):
                    r = Quaternion(axis, angle * share) if angle > 1e-12 else Quaternion()
                    mq = _rot(pbs[bone].matrix)
                    rel = mq.inverted() @ rc.inverted() @ r @ rc @ mq
                    d[bone] = list(held[bone] @ rel) if bone in held else list(rel)  # the layer: the hold, then this
                    rc = r @ rc
                top = part["bones"][-1]
                expected.append((top, _rot(pbs[top].matrix), rc))
            # verify: apply for a moment, the top bone of each part must have turned by the composed rotation
            kept = {b: pbs[b].matrix_basis.copy() for b in chain}
            held_cons = [pbs[b].constraints[LAYER] for b in keep if pbs[b].constraints.get(LAYER) is not None]
            try:
                for con in held_cons:  # the whole layer value is applied below
                    con.mute = True
                for b in chain:
                    _set_rotation(pbs[b], _basis_q(pbs[b]) @ Quaternion(d[b]))
                bpy.context.view_layer.update()
                worst = 0.0
                for top, before, rc in expected:
                    after = _rot(pbs[top].matrix)
                    achieved = after @ before.inverted()
                    err = achieved.rotation_difference(rc).angle
                    worst = max(worst, math.degrees(min(err, 2 * math.pi - err)))
                errors.append(worst)
            finally:
                for b, m in kept.items():
                    pbs[b].matrix_basis = m
                for con in held_cons:
                    con.mute = False
                bpy.context.view_layer.update()
            deltas.append(d)
    finally:
        for con in muted:
            con.mute = False
        scene.frame_set(saved)
    return {"chain": chain, "rotation_modes": {b: pbs[b].rotation_mode for b in chain}, "deltas": deltas,
            "report": {"max_error_deg": round(max(errors, default=0.0), 4), "measured_on": "evaluated_pose",
                       "from_held_pose": sorted(keep)}}


def solve_wave(request: dict[str, Any]) -> dict[str, Any]:
    arm = armature_object(request["character_id"])
    scene = bpy.context.scene
    bones, pbs = arm.data.bones, arm.pose.bones
    hand = request["hand_bone"]
    lower = bones[hand].parent
    upper = lower.parent if lower is not None else None
    if lower is None or upper is None:
        raise MBError("UNSUPPORTED_RIG", f"{hand!r} needs a forearm and an upper arm above it.", {"bone": hand})
    chain = [upper.name, lower.name, hand]
    axes = _axes(arm, request["forward"])
    side_out = axes["left"] if request["side"] == "left" else -axes["left"]
    reach = ((bones[lower.name].head_local - bones[upper.name].head_local).length +
             (bones[hand].head_local - bones[lower.name].head_local).length)
    # rest directions of the hand: toward the fingers (bone Y) and the palm normal (calibration)
    rest = bones[hand].matrix_local.to_3x3().normalized()
    y_r = (rest @ Vector((0.0, 1.0, 0.0))).normalized()
    p_r = Vector(request["palm_normal"]) if request.get("palm_normal") else axes["forward"].copy()
    p_r = (p_r - y_r * p_r.dot(y_r)).normalized()
    a_frame = Matrix((y_r, p_r, y_r.cross(p_r))).transposed()
    b_frame = Matrix((axes["up"], axes["forward"], axes["up"].cross(axes["forward"]))).transposed()
    lift = (b_frame @ a_frame.transposed()).to_quaternion()  # rest hand -> fingers up, palm forward
    muted = _mute(arm, chain)
    saved = scene.frame_current
    deltas, errors = [], []
    try:
        for k, t in enumerate(request["times"]):
            frame = scene.frame_start + t * scene.render.fps / scene.render.fps_base
            scene.frame_set(int(math.floor(frame)), subframe=frame - math.floor(frame))
            pose = {pb.name: pb.matrix.copy() for pb in pbs}
            shoulder = pose[upper.name].translation
            swing = Quaternion(axes["forward"], math.radians(request["swing_deg"][k]) * (1 if request["side"] == "left" else -1))
            rot = swing @ lift @ rest.to_quaternion()
            pos = shoulder + axes["up"] * 0.45 * reach + side_out * 0.32 * reach + axes["forward"] * 0.18 * reach
            target = Matrix.Translation(pos) @ rot.to_matrix().to_4x4()
            model = SimpleNamespace(rest={b.name: b.matrix_local.copy() for b in bones}, pose=pose,
                                    rest_inv={b.name: b.matrix_local.inverted() for b in bones})
            q = _two_bone(arm, model, chain, target)
            d = {b: list(_basis_q(pbs[b]).inverted() @ q[b]) for b in chain}
            kept = {b: pbs[b].matrix_basis.copy() for b in chain}
            try:
                for b in chain:
                    _set_rotation(pbs[b], _basis_q(pbs[b]) @ Quaternion(d[b]))
                bpy.context.view_layer.update()
                fingers_dir = pbs[hand].matrix.to_3x3().normalized() @ Vector((0.0, 1.0, 0.0))
                want = swing @ axes["up"]
                errors.append(math.degrees(fingers_dir.angle(want)))
            finally:
                for b, m in kept.items():
                    pbs[b].matrix_basis = m
                bpy.context.view_layer.update()
            deltas.append(d)
    finally:
        for con in muted:
            con.mute = False
        scene.frame_set(saved)
    return {"chain": chain, "rotation_modes": {b: pbs[b].rotation_mode for b in chain}, "deltas": deltas,
            "report": {"max_hand_error_deg": round(max(errors, default=0.0), 3), "measured_on": "evaluated_pose"}}
