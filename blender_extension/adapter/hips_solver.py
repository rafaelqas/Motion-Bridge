"""move_hips solver (schema 1.5): shift the pelvis with the feet planted, frame by frame, on the evaluated scene.

* the offset (down / forward / side, in leg lengths) becomes a translation of the pelvis in its own frame,
  applied after its animation by the layer's Action constraint (``local = animation @ T(d)``);
* each leg is classified:
  - ``rig_ik``: the shin has an IK constraint whose target does not follow the pelvis (the Mimic): the rig keeps
    the foot planted, MotionBridge only checks it;
  - ``solved``: an FK leg (a VRM, Mixamo): the thigh / shin / foot are solved with the two-bone solver of
    grasp_object so the foot keeps the exact matrix the animation gave it;
* every key is verified by applying the pose for a moment and measuring the feet and the pelvis.
"""

from __future__ import annotations

import math
from types import SimpleNamespace
from typing import Any

import bpy
from mathutils import Matrix, Quaternion, Vector

from ..vendor_core.motionbridge_core.errors import MBError
from . import limb
from .grasp_solver import _two_bone
from .look_solver import _basis_q, _set_rotation
from .reach_layer import held_delta
from .rig_inspector import armature_object

LAYER = "MB_reach"


def _leg_mode(arm: bpy.types.Object, pelvis: str, leg: list[str]) -> str:
    thigh, shin, foot = leg
    pelvis_tree = {pelvis} | {b.name for b in arm.data.bones[pelvis].children_recursive}
    for con in arm.pose.bones[shin].constraints:
        if con.type == "IK" and not con.mute and con.influence > 0.5:
            target_follows = con.target == arm and con.subtarget in pelvis_tree
            if not target_follows:
                return "rig_ik"
    if foot not in {b.name for b in arm.data.bones[shin].children_recursive}:
        return "rig_ik" if foot not in pelvis_tree else "free"
    return "solved"


def solve(request: dict[str, Any]) -> dict[str, Any]:
    arm = armature_object(request["character_id"])
    scene = bpy.context.scene
    bones, pbs = arm.data.bones, arm.pose.bones
    pelvis = request["pelvis"]
    legs = request["legs"]
    for b in [pelvis] + [x for leg in legs.values() for x in leg]:
        if b not in pbs:
            raise MBError("INVALID_PARAMETER", f"Bone {b!r} not found.", {"bone": b})
    modes = {side: (_leg_mode(arm, pelvis, leg) if request["plant_feet"] else "moves_with_hips") for side, leg in legs.items()}
    solved_legs = {side: leg for side, leg in legs.items() if modes[side] == "solved"}
    chain = [pelvis] + [b for leg in solved_legs.values() for b in leg]
    lengths = [(bones[leg[1]].head_local - bones[leg[0]].head_local).length +
               (bones[leg[2]].head_local - bones[leg[1]].head_local).length for leg in legs.values()]
    leg_len = sum(lengths) / len(lengths)
    up = (arm.matrix_world.inverted().to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized()
    fwd = Vector(request["forward"])
    fwd = (fwd - up * fwd.dot(up)).normalized()
    left = up.cross(fwd)
    off = request["offset"]
    v = (-up * off["down"] + fwd * off["forward"] + left * off["side"]) * leg_len
    pelvis_tree = {pelvis} | {b.name for b in bones[pelvis].children_recursive}
    mw = arm.matrix_world
    muted = []
    keep = set(request.get("keep_layer_bones") or ())  # schema 1.17: what earlier walks hold stays on
    for b in chain:
        con = pbs[b].constraints.get(LAYER)
        if con is not None and not con.mute and b not in keep:
            con.mute = True
            muted.append(con)
    saved = scene.frame_current
    deltas, locations = [], []
    drift, pelvis_err, stretched = [], [], 0
    weights = request.get("weights") or [1.0] * len(request["times"])
    full_v = v
    toes = {side: limb.toe_point(arm, leg[2]) for side, leg in legs.items()}
    thigh_len = {side: (bones[leg[1]].head_local - bones[leg[0]].head_local).length for side, leg in legs.items()}
    knee_sign: dict[str, float] = {}
    reversed_at = []
    try:
        for t, w in zip(request["times"], weights):
            frame = scene.frame_start + t * scene.render.fps / scene.render.fps_base
            scene.frame_set(int(math.floor(frame)), subframe=frame - math.floor(frame))
            fnow = scene.frame_current + scene.frame_subframe
            held = {b: held_delta(arm, b, fnow) if b in keep else (Quaternion(), Vector()) for b in chain}
            if w <= 1e-9:  # outside the move: exactly the animation (and what earlier walks hold)
                deltas.append({b: list(held[b][0]) for b in chain})
                locations.append({pelvis: [float(c) for c in held[pelvis][1]]})
                continue
            v = full_v * w  # the hips' offset at this key; the legs are solved for it
            pose = {pb.name: pb.matrix.copy() for pb in pbs}
            d_local = pose[pelvis].to_3x3().inverted() @ v
            d: dict[str, list[float]] = {pelvis: list(held[pelvis][0])}
            shifted = {n: (Matrix.Translation(v) @ m if n in pelvis_tree else m) for n, m in pose.items()}
            model = SimpleNamespace(rest={b.name: b.matrix_local.copy() for b in bones}, pose=shifted,
                                    rest_inv={b.name: b.matrix_local.inverted() for b in bones})
            for side, (thigh, shin, foot) in legs.items():  # this rig's bend direction, read at the first key
                if side not in knee_sign:
                    ff = limb.front(pbs[foot].head, limb.toe_position(arm, toes[side]), up, fwd)
                    knee_sign[side] = limb.knee_sign(pbs[thigh].head, pbs[shin].head, pbs[foot].head, ff, thigh_len[side])
            for side, (thigh, shin, foot) in solved_legs.items():
                reach = (bones[shin].head_local - bones[thigh].head_local).length + \
                        (bones[foot].head_local - bones[shin].head_local).length
                if (pose[foot].translation - shifted[thigh].translation).length > 0.999 * reach:
                    stretched += 1
                ff = limb.front(pbs[foot].head, limb.toe_position(arm, toes[side]), up, fwd)
                hint = limb.pole_hint(shifted[thigh].translation, shifted[shin].translation, pose[foot].translation,
                                      ff, knee_sign[side], thigh_len[side])
                q = _two_bone(arm, model, [thigh, shin, foot], pose[foot], hint)
                for b in (thigh, shin, foot):
                    d[b] = list(_basis_q(pbs[b]).inverted() @ q[b])
            # verify on the evaluated pose: pelvis translation + leg deltas, for a moment
            feet_before = {side: mw @ pbs[leg[2]].head for side, leg in legs.items()}
            pelvis_before = mw @ pbs[pelvis].head
            kept = {b: (pbs[b].matrix_basis.copy()) for b in chain}
            # the deltas replace what earlier walks hold (schema 1.17): measure without that layer, or it counts twice
            held_off = [pbs[b].constraints[LAYER] for b in chain if b in keep and pbs[b].constraints.get(LAYER) is not None
                        and not pbs[b].constraints[LAYER].mute]
            for con in held_off:
                con.mute = True
            try:
                hq, hl = held[pelvis]
                pbs[pelvis].matrix_basis = (pbs[pelvis].matrix_basis @ Matrix.Translation(hl + hq @ d_local)
                                            @ hq.to_matrix().to_4x4())
                for b in chain[1:]:
                    _set_rotation(pbs[b], _basis_q(pbs[b]) @ Quaternion(d[b]))
                bpy.context.view_layer.update()
                if request["plant_feet"]:
                    drift.append(max((mw @ pbs[leg[2]].head - feet_before[side]).length for side, leg in legs.items()))
                pelvis_err.append(((mw @ pbs[pelvis].head - pelvis_before) - mw.to_3x3() @ v).length)
                for side, (thigh, shin, foot) in legs.items():  # the knee must never bend the other way
                    ff = limb.front(pbs[foot].head, limb.toe_position(arm, toes[side]), up, fwd)
                    if limb.reversed_knee(pbs[thigh].head, pbs[shin].head, pbs[foot].head, ff, knee_sign[side], thigh_len[side]):
                        reversed_at.append({"seconds": round(t, 4), "leg": side})
            finally:
                for b, m in kept.items():
                    pbs[b].matrix_basis = m
                for con in held_off:
                    con.mute = False
                bpy.context.view_layer.update()
            deltas.append(d)
            # over a held layer M = T(l) R(q): M @ T(d) = T(l + R d) R(q)
            locations.append({pelvis: [float(c) for c in (held[pelvis][1] + held[pelvis][0] @ d_local)]})
    finally:
        for con in muted:
            con.mute = False
        scene.frame_set(saved)
    scale = mw.to_scale()[0]
    return {
        "chain": chain, "rotation_modes": {b: pbs[b].rotation_mode for b in chain}, "deltas": deltas,
        "locations": locations,
        "report": {"legs_mode": modes, "max_foot_drift": round(max(drift, default=0.0), 6),
                   "max_pelvis_error": round(max(pelvis_err, default=0.0), 6), "stretched_keys": stretched,
                   "knee_reversed_keys": len(reversed_at), "knee_reversed_at": reversed_at[:10],
                   "leg_length": round(leg_len * scale, 5), "offset_world": [round(c, 5) for c in (mw.to_3x3() @ full_v)],
                   "measured_on": "evaluated_pose"},
    }
