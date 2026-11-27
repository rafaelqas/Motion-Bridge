"""repair_animation (schema 1.20): fix an animation the agent (or anyone) made, in one call, on the evaluated scene.

* ``detect_contacts``: when each foot is on the ground in the animation as it is: near the height it stands at in
  the rest pose and barely moving, for a few frames; and how far it drifts while there (a sliding foot).
* ``smooth_pops``: a bone turning more than the limit in one frame (relative to its parent) is eased over the frames
  around it, as few as it takes, so the motion keeps its timing. Bones an IK constraint moves are left to the rig.

The feet themselves are planted by ``joint_solver.solve`` with these contacts (the legs solved to keep each foot where
the contact begins); the engine joins both into one layer.
"""

from __future__ import annotations

import math
from typing import Any

import bpy
from mathutils import Matrix, Quaternion, Vector

from . import limb
from .rig_inspector import armature_object

LAYER = "MB_reach"
NEAR_GROUND = 0.04  # leg lengths above the rest height that still count as on the ground
STILL = 0.02  # leg lengths per frame a foot on the ground may move (more is a step)
MIN_FRAMES = 3


def _frame(scene, t: float) -> None:
    f = scene.frame_start + t * scene.render.fps / scene.render.fps_base
    scene.frame_set(int(math.floor(f)), subframe=f - math.floor(f))


def detect_contacts(request: dict[str, Any]) -> dict[str, Any]:
    arm = armature_object(request["character_id"])
    scene = bpy.context.scene
    bones, pbs = arm.data.bones, arm.pose.bones
    legs = request["legs"]
    times = request["times"]
    up = (arm.matrix_world.inverted().to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized()
    leg_len = sum((bones[s].head_local - bones[t].head_local).length + (bones[f].head_local - bones[s].head_local).length
                  for t, s, f in legs.values()) / max(1, len(legs))
    toes = {side: limb.toe_point(arm, foot) for side, (_t, _s, foot) in legs.items()}
    rest = {}
    for side, (_t, _s, foot) in legs.items():
        tb, end = toes[side]
        toe_rest = bones[tb].head_local if end == "head" else bones[tb].tail_local
        rest[side] = (bones[foot].head_local.dot(up), toe_rest.dot(up))
    track: dict[str, list[tuple[Vector, Vector]]] = {side: [] for side in legs}
    saved = scene.frame_current
    try:
        for t in times:
            _frame(scene, t)
            for side, (_t, _s, foot) in legs.items():
                track[side].append((pbs[foot].head.copy(), limb.toe_position(arm, toes[side])))
    finally:
        scene.frame_set(saved)
    out, drift = [], []
    for side, pts in track.items():
        h_a, h_t = rest[side]
        on = []
        for i, (ank, toe) in enumerate(pts):
            low = min(ank.dot(up) - h_a, toe.dot(up) - h_t) < NEAR_GROUND * leg_len
            if i == 0:
                mv = (pts[1][1] - toe) if len(pts) > 1 else Vector()
            else:
                mv = toe - pts[i - 1][1]
            mv = mv - up * mv.dot(up)
            on.append(low and mv.length < STILL * leg_len)
        i = 0
        while i < len(on):
            if not on[i]:
                i += 1
                continue
            j = i
            while j + 1 < len(on) and (on[j + 1] or (j + 2 < len(on) and on[j + 2])):
                j += 1
            if j - i + 1 >= MIN_FRAMES:
                ref = pts[i][1]
                d = max(((p[1] - ref) - up * (p[1] - ref).dot(up)).length for p in pts[i:j + 1]) / leg_len
                out.append({"foot": side, "from_seconds": round(times[i], 6), "to_seconds": round(times[j], 6),
                            "drift_leg": round(d, 4)})
                drift.append(d)
            i = j + 1
    out.sort(key=lambda c: (c["from_seconds"], c["foot"]))
    return {"contacts": out, "max_drift_leg": round(max(drift, default=0.0), 4), "leg_length": round(leg_len, 5)}


def _ik_moved(arm) -> set[str]:
    """Bones an IK constraint places (the constraint's bone and its chain): the rig's IK owns them."""
    out = set()
    for pb in arm.pose.bones:
        for con in pb.constraints:
            if con.type == "IK" and not con.mute and con.influence > 0.0:
                b, n = pb, con.chain_count or 1000
                while b is not None and n > 0:
                    out.add(b.name)
                    b, n = b.parent, n - 1
    return out


def smooth_pops(request: dict[str, Any]) -> dict[str, Any]:
    arm = armature_object(request["character_id"])
    scene = bpy.context.scene
    bones, pbs = arm.data.bones, arm.pose.bones
    times = request["times"]
    limit = float(request.get("max_step_deg", 30.0))
    skip = set(request.get("skip_bones") or ())
    ik = _ik_moved(arm)
    wanted = [b for b in request["bones"] if b in pbs and b not in skip]
    rate = scene.render.fps / scene.render.fps_base
    mats: list[dict[str, Matrix]] = []
    saved = scene.frame_current
    try:
        for t in times:
            _frame(scene, t)
            mats.append({pb.name: pb.matrix.copy() for pb in pbs})
    finally:
        scene.frame_set(saved)

    def local(i: int, b: str) -> Quaternion:
        p = bones[b].parent
        m = mats[i][b] if p is None else mats[i][p.name].inverted() @ mats[i][b]
        return m.to_quaternion().normalized()

    found, smoothed, left_to_ik = [], {}, []
    new_local: dict[str, dict[int, Quaternion]] = {}
    for b in wanted:
        q = [local(i, b) for i in range(len(times))]
        steps = []
        for i in range(1, len(q)):
            frames = max(1e-6, (times[i] - times[i - 1]) * rate)
            a = q[i - 1].rotation_difference(q[i]).angle
            steps.append(math.degrees(min(a, 2 * math.pi - a)) / max(1.0, frames))
        bad = [i + 1 for i, s in enumerate(steps) if s > limit]
        if not bad:
            continue
        found.append({"bone": b, "worst_deg_per_frame": round(max(steps), 1),
                      "seconds": round(times[bad[0]], 4)})
        if b in ik:
            left_to_ik.append(b)
            continue
        windows: list[list[int]] = []
        for i in bad:
            for k in range(1, 13):  # the fewest frames around the pop that bring every step under the limit
                a_, c_ = max(0, i - 1 - k), min(len(q) - 1, i + k)
                ang = q[a_].rotation_difference(q[c_]).angle
                ang = math.degrees(min(ang, 2 * math.pi - ang))
                if ang * 1.5 / max(1, c_ - a_) <= limit or (a_ == 0 and c_ == len(q) - 1):
                    break
            if windows and a_ <= windows[-1][1]:
                windows[-1][1] = max(windows[-1][1], c_)
            else:
                windows.append([a_, c_])
        mine = new_local.setdefault(b, {})
        for a_, c_ in windows:
            qa, qc = q[a_], q[c_]
            if qa.dot(qc) < 0:
                qc = -qc
            for j in range(a_ + 1, c_):
                u = (j - a_) / (c_ - a_)
                mine[j] = qa.slerp(qc, u * u * (3 - 2 * u))
        smoothed[b] = [[round(times[a_], 4), round(times[c_], 4)] for a_, c_ in windows]
    chain = [b for b in wanted if b in new_local]
    order = sorted(chain, key=lambda n: len(bones[n].parent_recursive))
    deltas = []
    for i in range(len(times)):
        final: dict[str, Matrix] = {}

        def F(n: str) -> Matrix:
            if n in final:
                return final[n]
            p = bones[n].parent
            if n in new_local and i in new_local[n]:
                par = F(p.name) if p else Matrix.Identity(4)
                m = par @ Matrix.Translation((mats[i][p.name].inverted() @ mats[i][n]).translation if p else mats[i][n].translation) \
                    @ new_local[n][i].to_matrix().to_4x4()
            else:
                m = (F(p.name) @ mats[i][p.name].inverted() @ mats[i][n]) if p else mats[i][n]
            final[n] = m
            return m
        d = {}
        for b in order:
            p = bones[b].parent
            M = (F(p.name) @ mats[i][p.name].inverted() @ mats[i][b]) if p else mats[i][b]
            D = M.inverted() @ F(b)
            d[b] = list(D.to_quaternion().normalized())
        deltas.append(d)
    return {"chain": chain, "rotation_modes": {b: pbs[b].rotation_mode for b in chain}, "deltas": deltas,
            "report": {"pops_found": found, "smoothed": smoothed, "left_to_rig_ik": left_to_ik}}
