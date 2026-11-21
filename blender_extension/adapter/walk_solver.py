"""walk solver (schema 1.7; explicit footfalls 1.8): steps with planted feet, on the evaluated scene.

The step plan (footfalls, timing, body travel, sway, arm swing) comes from ``motionbridge_core.gait``; here it
becomes poses, as a layer over the body's own animation (ADR-010):

* **Footfalls.** Planned from an intent (``gait.plan_steps``) or given by the agent: "this ankle lands at
  (forward, left) from where the character stood, facing turn_deg, at land_seconds". Either way they are checked
  before anything is solved (``_check_footfalls``): a step longer than the legs allow, feet too close, crossed or
  twisted, a swing through the other foot are refused with the footfall and the reason.
* **Travel.** The character's transform ``C(x, y, yaw)`` (forward, left, turning about the world's up
  through the pelvis) goes on the ``root`` bone when the pelvis has one above it (it then stays after the walk:
  the character ends where it walked to), otherwise on the pelvis.
* **Feet.** Each plant is the foot's own animated pose at the moment it lands, carried by ``C`` of that footfall;
  between plants the foot glides (smoothstep) and lifts (sine). FK legs are solved with the two-bone solver of
  grasp_object; legs the rig plants with IK (the Mimic) get their IK target moved, and the pole follows the body.
* **Hips height.** Per key, the pelvis goes down exactly as much as the legs need to reach the feet (plus a small
  crouch), smoothed so it never goes back up into a stretched leg: the walk's natural bob comes out of the geometry.
* Every key is verified by applying the pose for a moment and measuring the feet on the evaluated pose.
"""

from __future__ import annotations

import math
import time
from types import SimpleNamespace
from typing import Any

import bpy
from mathutils import Matrix, Quaternion, Vector

from ..vendor_core.motionbridge_core import gait
from ..vendor_core.motionbridge_core.errors import MBError
from ..vendor_core.motionbridge_core.look import key_times
from .grasp_solver import _two_bone
from . import limb
from .hips_solver import _leg_mode
from .look_solver import _basis_q, _target_world
from .rig_inspector import armature_object

LAYER = "MB_reach"
REACH_MARGIN = 0.985
MAX_STRIDE = 1.6  # leg lengths between the ankles when a foot lands
MIN_GAP = 0.5  # of the ankles' distance at the start: closer than this, the feet collide
MAX_FEET_ANGLE = 90.0  # degrees between the two feet


def _frame(scene, t: float) -> None:
    f = scene.frame_start + t * scene.render.fps / scene.render.fps_base
    scene.frame_set(int(math.floor(f)), subframe=f - math.floor(f))


def _basis(pb) -> Matrix:
    return Matrix.LocRotScale(pb.location, _basis_q(pb), pb.scale)


def _rest_rel(bone) -> Matrix:
    return bone.parent.matrix_local.inverted() @ bone.matrix_local if bone.parent else bone.matrix_local.copy()


def _lerp_matrix(a: Matrix, b: Matrix, u: float) -> Matrix:
    if u <= 0.0:
        return a.copy()
    if u >= 1.0:
        return b.copy()
    la, ra, sa = a.decompose()
    lb, rb, sb = b.decompose()
    return Matrix.LocRotScale(la.lerp(lb, u), ra.slerp(rb, u), sa.lerp(sb, u))


def _ik_of(arm, shin: str):
    for con in arm.pose.bones[shin].constraints:
        if con.type == "IK" and not con.mute and con.influence > 0.5:
            return con
    return None


def _drop_needed(hip: Vector, foot: Vector, reach: float, up: Vector, already: float = 0.0) -> tuple[float, bool]:
    """How far the hip must go down (along -up) so the foot is within reach; (drop, impossible). ``already``: how
    stretched the animation itself has the leg (a character standing with straight legs keeps them so)."""
    v = hip - foot
    r = max(REACH_MARGIN * reach, already)
    vu = v.dot(up)
    disc = vu * vu - v.length_squared + r * r
    if disc < 0:
        return max(0.0, vu), True
    return max(0.0, vu - math.sqrt(disc)), False


def _smooth_floor(values: list[float], times: list[float], half: float) -> list[float]:
    """A smooth curve never below ``values``: max over +-half, then the mean over +-half."""
    mx = [max(v for v, s in zip(values, times) if abs(s - t) <= half + 1e-9) for t in times]
    out = []
    for t in times:
        win = [m for m, s in zip(mx, times) if abs(s - t) <= half + 1e-9]
        out.append(max(sum(win) / len(win), 0.0))
    return [max(o, v) for o, v in zip(out, values)]


def _flat(v: Vector, up: Vector) -> Vector:
    return v - up * v.dot(up)


def _check_footfalls(sched: dict[str, Any], ankles: dict[str, list[Vector]], up: Vector, fwd: Vector,
                     leg_len: float, scale: float, custom: bool) -> None:
    """Refuse footfalls no body can do, before solving anything (INVALID_PARAMETER with the footfall and reason).

    ``ankles``: per foot, where its ankle is at each plant (armature space). Checked when each foot lands, against
    where the other foot stands then, and along each swing: the step is not longer than MAX_STRIDE leg lengths, the
    feet are not closer than MIN_GAP of their distance at the start, the left foot stays on the left of the right
    one (legs never cross), and the feet are not turned more than MAX_FEET_ANGLE apart."""
    left = up.cross(fwd)
    gap0 = _flat(ankles["left"][0] - ankles["right"][0], up).length
    min_gap = MIN_GAP * gap0
    at = {side: 0 for side in ankles}  # current plant of each foot
    plants = sched["plants"]

    def lateral(pl: Vector, pr: Vector, yaw_l: float, yaw_r: float) -> float:
        mean = math.radians(0.5 * (yaw_l + yaw_r))
        side_v = Quaternion(up, mean) @ left
        return _flat(pl - pr, up).dot(side_v)

    for i, f in enumerate(sched["footfalls"]):
        foot, o = f["foot"], gait.other(f["foot"])
        k_from, k_to, k_o = at[foot], at[foot] + 1, at[o]
        new, stand = ankles[foot][k_to], ankles[o][k_o]
        yaw_new, yaw_o = plants[foot][k_to]["yaw"], plants[o][k_o]["yaw"]
        field = f"payload.footfalls[{i}]" if custom else "payload"

        def refuse(reason: str, message: str, action: str, **extra: Any) -> None:
            raise MBError("INVALID_PARAMETER", message, dict({"field": field, "reason": reason, "footfall": i,
                                                              "foot": foot, "action": action}, **extra))

        dist = _flat(new - stand, up).length
        if dist > MAX_STRIDE * leg_len:
            refuse("step_too_long", "This step is longer than the legs allow.",
                   "land the foot closer to the other one", distance=round(dist * scale, 4),
                   max_distance=round(MAX_STRIDE * leg_len * scale, 4))
        ang = abs(gait._wrap(yaw_new - yaw_o))
        if ang > MAX_FEET_ANGLE:
            refuse("feet_twisted", "The feet would point too far apart.", "turn in smaller steps",
                   angle_deg=round(ang, 2), max_angle_deg=MAX_FEET_ANGLE)
        pl, pr = (new, stand) if foot == "left" else (stand, new)
        yl, yr = (yaw_new, yaw_o) if foot == "left" else (yaw_o, yaw_new)
        if lateral(pl, pr, yl, yr) < 0.0:
            refuse("feet_crossed", "The legs would cross: the left foot must stay on the left of the right one.",
                   "place the foot on its own side")
        if dist < min_gap:
            refuse("feet_too_close", "The feet would land on top of each other.",
                   "leave room between the feet", distance=round(dist * scale, 4),
                   min_distance=round(min_gap * scale, 4))
        # along the swing (the ankle glides from its last plant to the new one)
        old = ankles[foot][k_from]
        yaw_old = plants[foot][k_from]["yaw"]
        for j in range(1, 10):
            u = gait._smooth(j / 10)
            a = old.lerp(new, u)
            ya = yaw_old + (yaw_new - yaw_old) * u
            d = _flat(a - stand, up).length
            al, ar = (a, stand) if foot == "left" else (stand, a)
            yl_, yr_ = (ya, yaw_o) if foot == "left" else (yaw_o, ya)
            if d < min_gap or lateral(al, ar, yl_, yr_) < 0.0:
                refuse("swing_hits_foot", "On its way, the foot would pass through the other foot.",
                       "step around it in two footfalls, or keep more room between the feet",
                       distance=round(d * scale, 4), min_distance=round(min_gap * scale, 4))
        at[foot] = k_to


def solve(request: dict[str, Any]) -> dict[str, Any]:
    started = time.time()
    arm = armature_object(request["character_id"])
    scene = bpy.context.scene
    bones, pbs = arm.data.bones, arm.pose.bones
    mw = arm.matrix_world
    scale = mw.to_scale()[0]
    pelvis, legs, root = request["pelvis"], request["legs"], request.get("root")
    for b in [pelvis] + ([root] if root else []) + [x for leg in legs.values() for x in leg]:
        if b not in pbs:
            raise MBError("INVALID_PARAMETER", f"Bone {b!r} not found.", {"bone": b})
    if set(legs) != {"left", "right"}:
        raise MBError("UNSUPPORTED_RIG", "Walking needs a left and a right leg.", {"legs": sorted(legs)})
    # per leg: who carries the foot (the effector) and whether MotionBridge solves the leg
    effector, solved, poles, modes = {}, {}, [], {}
    seeded = {}  # IK legs without a pole: Blender's IK starts from the bones' own rotation, so they get a forward bend
    for side, (thigh, shin, foot) in legs.items():
        mode = _leg_mode(arm, pelvis, [thigh, shin, foot])
        modes[side] = mode
        if mode == "solved":
            effector[side] = foot
            solved[side] = [thigh, shin, foot]
            continue
        con = _ik_of(arm, shin)
        if con is not None:
            if con.target != arm or con.subtarget not in pbs:
                raise MBError("UNSUPPORTED_RIG", f"The IK target of {shin!r} is not a bone of this armature.",
                              {"bone": shin, "action": "walking needs the foot controls inside the armature"})
            effector[side] = con.subtarget
            if con.pole_target == arm and con.pole_subtarget in pbs:
                poles.append(con.pole_subtarget)
            else:
                seeded[side] = [thigh, shin, foot]
        else:
            effector[side] = foot
    root_tree = ({root} | {b.name for b in bones[root].children_recursive}) if root else set()
    pelvis_tree = {pelvis} | {b.name for b in bones[pelvis].children_recursive}
    movers = ([root] if root else []) + [pelvis]
    movers += [e for side, e in effector.items() if side not in solved and e not in movers]
    movers += [p for p in poles if p not in movers]
    chain = movers + [b for leg in solved.values() for b in leg] + [b for leg in seeded.values() for b in leg[:2]]
    reach = {side: (bones[s].head_local - bones[t].head_local).length + (bones[f].head_local - bones[s].head_local).length
             for side, (t, s, f) in legs.items()}
    leg_len = sum(reach.values()) / 2
    up = (mw.inverted().to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized()
    fwd = Vector(request["forward"])
    fwd = (fwd - up * fwd.dot(up)).normalized()
    left = up.cross(fwd)

    muted = []
    for b in chain:
        con = pbs[b].constraints.get(LAYER)
        if con is not None and not con.mute:
            con.mute = True
            muted.append(con)
    saved = scene.frame_current
    try:
        start = float(request["start_seconds"])
        _frame(scene, start)
        pivot = pbs[pelvis].head.copy()
        rate = scene.render.fps / scene.render.fps_base
        swing_fraction = float(request["swing_fraction"])
        given = request.get("footfalls")
        target_label, dist_world = None, 0.0
        if given:
            # explicit footfalls: "this ankle lands here (from where the character stood), facing this way, then"
            step_seconds = 1.0 / float(request["steps_per_second"])
            ftimes = gait.footfall_times(given, start, step_seconds, swing_fraction)
            origin = _flat(pivot, up)
            yaw_now = {"left": 0.0, "right": 0.0}
            falls_xy = []
            for i, (f, (lift, land)) in enumerate(zip(given, ftimes)):
                foot = f["foot"]
                yaw = float(f["turn_deg"]) if f.get("turn_deg") is not None else yaw_now[foot]
                yaw_now[foot] = yaw
                if f.get("point") is not None:
                    goal = _flat(mw.inverted() @ Vector(f["point"]), up)
                else:
                    at_ = f.get("at") or {}
                    goal = origin + (fwd * float(at_.get("forward", 0.0)) + left * float(at_.get("left", 0.0))) / scale
                _frame(scene, land)
                ankle = pbs[legs[foot][2]].head.copy()  # the animation's ankle when it lands, before moving
                turned = Quaternion(up, math.radians(yaw)) @ (ankle - pivot)
                rhs = _flat(goal - pivot - turned, up)
                falls_xy.append({"foot": foot, "x": rhs.dot(fwd), "y": rhs.dot(left), "yaw": yaw,
                                 "land_seconds": land, "swing_seconds": land - lift})
            plan = gait.plan_footfalls(falls_xy, min_advance=0.05 * leg_len)
            dist_world = plan["distance"] * scale
        else:
            # distance and direction (armature space)
            target = request.get("target")
            if target:
                world, label = _target_world(scene, target)
                here = mw @ pivot
                flat = world - here
                flat.z = 0.0
                fwd_w = (mw.to_3x3() @ fwd)
                fwd_w.z = 0.0
                stop = float(request.get("stop_distance", 0.0))
                dist_world = max(0.0, flat.length - stop)
                direction = math.degrees(math.atan2(fwd_w.normalized().cross(flat.normalized()).z,
                                                    fwd_w.normalized().dot(flat.normalized()))) if flat.length > 1e-9 else 0.0
                target_label = label
            else:
                dist_world = float(request.get("distance", 0.0))
                direction = float(request.get("direction_deg", 0.0))
            distance = dist_world / scale
            plan = gait.plan_steps(distance, direction, face=request.get("face", "travel"),
                                   turn_deg=float(request.get("turn_deg", 0.0)),
                                   step_length=float(request["step_length"]) * leg_len,
                                   max_turn_per_step_deg=float(request["max_turn_per_step_deg"]),
                                   lead=request.get("lead", "auto"))
            if request.get("duration_seconds"):
                step_seconds = float(request["duration_seconds"]) / (plan["steps"] + swing_fraction)
            else:
                step_seconds = 1.0 / float(request["steps_per_second"])
        sched = gait.schedule(plan, start, step_seconds, swing_fraction)
        end = sched["end_seconds"]
        times = key_times(start, end, rate, int(request["sample_step_frames"]))
        samples = gait.sample(sched, times)
        travel = Quaternion(up, math.radians(plan["direction_deg"])) @ fwd

        def C(x: float, y: float, yaw: float) -> Matrix:
            return (Matrix.Translation(pivot + fwd * x + left * y) @ Quaternion(up, math.radians(yaw)).to_matrix().to_4x4()
                    @ Matrix.Translation(-pivot))

        # each plant: the effector's own pose when the foot lands, carried by C of that footfall
        toes = {side: limb.toe_point(arm, legs[side][2]) for side in legs}

        def toe_pos(side: str, pose_now: dict[str, Matrix] | None) -> Vector:
            """The ball of the foot: from the evaluated pose, or from a pose dict (armature space)."""
            tb, end_ = toes[side]
            if pose_now is None:
                return (pbs[tb].head if end_ == "head" else pbs[tb].tail).copy()
            m = pose_now[tb]
            return (m @ Vector((0.0, bones[tb].length, 0.0))) if end_ == "tail" else m.translation.copy()

        plant_m: dict[str, list[Matrix]] = {}
        pivots: dict[str, list[Vector]] = {}  # the ball of the foot at each plant: the heel rolls up over it
        ankles: dict[str, list[Vector]] = {}  # the ankle at each plant
        for side in ("left", "right"):
            plant_m[side], pivots[side], ankles[side] = [], [], []
            for pl in sched["plants"][side]:
                _frame(scene, pl["t"])
                c = C(pl["x"], pl["y"], pl["yaw"])
                plant_m[side].append(c @ pbs[effector[side]].matrix)
                tb, end_ = toes[side]
                pivots[side].append(c @ (pbs[tb].head if end_ == "head" else pbs[tb].tail))
                ankles[side].append(c @ pbs[legs[side][2]].head)
        _check_footfalls(sched, ankles, up, fwd, leg_len, scale, bool(given))
        # which way each knee bends in this rig, read once at the start of the walk
        _frame(scene, start)
        thigh_len = {s: (bones[legs[s][1]].head_local - bones[legs[s][0]].head_local).length for s in legs}
        knee_sign = {}
        for side, (thigh, shin, foot) in legs.items():
            ff = limb.front(pbs[foot].head, toe_pos(side, None), up, fwd)
            knee_sign[side] = limb.knee_sign(pbs[thigh].head, pbs[shin].head, pbs[foot].head, ff, thigh_len[side])

        lift_h = float(request["lift"]) * leg_len
        sway_h = float(request["sway"]) * leg_len
        crouch = float(request["crouch"]) * leg_len
        T = step_seconds

        # heel-off: in the last half step before a foot lifts, its heel rolls up over the ball (the leg stays
        # long without the hips dropping); in the air the foot comes back flat for the landing. How far it rolls
        # depends on how far that step goes forward along the foot (none for a side-step, a step back or a turn).
        roll_full = math.radians(float(request["foot_roll_deg"]))
        for side in ("left", "right"):
            for sw in sched["swings"][side]:
                a, b = ankles[side][sw["from"]], ankles[side][sw["to"]]
                foot_fwd = Quaternion(up, math.radians(sched["plants"][side][sw["from"]]["yaw"])) @ fwd
                ahead_ = _flat(b - a, up).dot(foot_fwd)
                sw["roll"] = roll_full * max(0.0, min(1.0, ahead_ / leg_len))
        roll_max = max([sw["roll"] for side in sched["swings"] for sw in sched["swings"][side]], default=0.0)
        roll_lead = 0.5 * T

        def rolled(side: str, k: int, angle: float) -> Matrix:
            if angle <= 1e-9:
                return plant_m[side][k]
            yaw = sched["plants"][side][k]["yaw"]
            axis = Quaternion(up, math.radians(yaw)) @ left
            p = pivots[side][k]
            return (Matrix.Translation(p) @ Quaternion(axis, angle).to_matrix().to_4x4() @ Matrix.Translation(-p)
                    @ plant_m[side][k])

        def effector_target(side: str, g: dict[str, Any]) -> Matrix:
            f = g["feet"][side]
            if f["planted"]:
                nxt = [sw for sw in sched["swings"][side] if sw["lift"] > g["t"] - 1e-9]
                angle = nxt[0]["roll"] * gait._smooth((g["t"] - (nxt[0]["lift"] - roll_lead)) / roll_lead) if nxt else 0.0
                return rolled(side, f["from"], angle)
            sw = next(sw for sw in sched["swings"][side] if sw["to"] == f["to"])
            m = _lerp_matrix(rolled(side, f["from"], sw["roll"]), plant_m[side][f["to"]], f["blend"])
            return Matrix.Translation(up * (lift_h * f["lift"])) @ m

        def body_x(g: dict[str, Any], drop: float) -> tuple[Matrix, Matrix]:
            b = g["body"]
            cb = C(b["x"], b["y"], b["yaw"])
            side_v = Quaternion(up, math.radians(b["yaw"])) @ left
            return cb, Matrix.Translation(side_v * (sway_h * b["sway"]) - up * drop) @ cb

        # pass 1: how low the hips must go at each key for the legs to reach
        need, impossible = [], 0
        for g in samples:
            _frame(scene, g["t"])
            pose = {n: pbs[n].matrix.copy() for n in {pelvis, *effector.values()} | {x for leg in legs.values() for x in leg}}
            _cb, xp = body_x(g, 0.0)
            worst = 0.0
            for side, (thigh, _shin, foot) in legs.items():
                et = effector_target(side, g)
                foot_t = (et @ pose[effector[side]].inverted() @ pose[foot]).translation
                d, bad = _drop_needed((xp @ pose[thigh]).translation, foot_t, reach[side], up,
                                      (pose[thigh].translation - pose[foot].translation).length)
                impossible += bad
                worst = max(worst, d)
            need.append(worst)
        drop = _smooth_floor(need, times, T / 4)
        for i, t in enumerate(times):  # the crouch comes in during the weight shift and goes out as the body settles
            w = gait._smooth((t - start) / (0.5 * T)) * gait._smooth((end - t) / (0.5 * T))
            edge = gait._smooth((t - start) / (0.25 * T)) * gait._smooth((end - t) / (0.25 * T))
            # the smoothing must not lower the hips before anything moves (never below what the legs need)
            drop[i] = max(drop[i] * edge, need[i], crouch * w)

        # pass 2: the deltas, verified on the evaluated pose
        model_rest = {b.name: b.matrix_local.copy() for b in bones}
        model_rest_inv = {b.name: b.matrix_local.inverted() for b in bones}
        deltas, locations = [], []
        foot_err, pelvis_err, reversed_at = [], [], []
        for g, dz in zip(samples, drop):
            _frame(scene, g["t"])
            pose = {pb.name: pb.matrix.copy() for pb in pbs}
            cb, xp = body_x(g, dz)

            def moved(name: str) -> Matrix:
                if name in pelvis_tree:
                    return xp @ pose[name]
                if name in root_tree:
                    return cb @ pose[name]
                return pose[name]

            targets = {}
            if root:
                targets[root] = cb @ pose[root]
            targets[pelvis] = xp @ pose[pelvis]
            ets = {side: effector_target(side, g) for side in legs}
            for side, e in effector.items():
                if side not in solved:
                    targets[e] = ets[side]
            for p in poles:
                targets[p] = cb @ pose[p]
            new_pose = {n: moved(n) for n in pose}
            new_pose.update(targets)
            d: dict[str, list[float]] = {}
            loc: dict[str, list[float]] = {}
            for name in movers:
                bone = bones[name]
                parent_new = new_pose[bone.parent.name] if bone.parent else Matrix.Identity(4)
                new_basis = (parent_new @ _rest_rel(bone)).inverted() @ targets[name]
                delta = _basis(pbs[name]).inverted() @ new_basis
                q = delta.to_3x3().normalized().to_quaternion()
                d[name] = list(q)
                loc[name] = [float(c) for c in delta.translation]
            model = SimpleNamespace(rest=model_rest, pose=new_pose, rest_inv=model_rest_inv)
            body_fwd = Quaternion(up, math.radians(g["body"]["yaw"])) @ fwd
            for side, (thigh, shin, foot) in solved.items():
                # the bend plane of the leg itself (moved with the body), or the front of the target foot when straight
                carry = ets[side] @ pose[effector[side]].inverted()
                ff = limb.front((carry @ pose[foot]).translation, carry @ toe_pos(side, pose), up, body_fwd)
                hint = limb.pole_hint(new_pose[thigh].translation, new_pose[shin].translation, new_pose[foot].translation,
                                      ff, knee_sign[side], thigh_len[side])
                if ((new_pose[thigh].translation - pose[thigh].translation).length < 1e-7 * leg_len
                        and (ets[side].translation - pose[foot].translation).length < 1e-7 * leg_len
                        and ets[side].to_3x3().normalized().to_quaternion().rotation_difference(
                            pose[foot].to_3x3().normalized().to_quaternion()).angle < 1e-6):
                    for b in (thigh, shin, foot):  # nothing moved: exactly the animation (no solver round-off)
                        d[b] = [1.0, 0.0, 0.0, 0.0]
                    continue
                q = _two_bone(arm, model, [thigh, shin, foot], ets[side], hint)
                for b in (thigh, shin, foot):
                    d[b] = list(_basis_q(pbs[b]).inverted() @ q[b])
            for side, (thigh, shin, foot) in seeded.items():
                # no pole: the rig's IK decides the bend from where the bones already are; start it bent forward
                carry = ets[side] @ pose[effector[side]].inverted()
                ff = limb.front((carry @ pose[foot]).translation, carry @ toe_pos(side, pose), up, body_fwd)
                hint = limb.pole_hint(new_pose[thigh].translation, new_pose[shin].translation, new_pose[foot].translation,
                                      ff, knee_sign[side], thigh_len[side])
                q = _two_bone(arm, model, [thigh, shin, foot], carry @ pose[foot], hint)
                for b in (thigh, shin):
                    d[b] = list(_basis_q(pbs[b]).inverted() @ q[b])
            # verify: apply for a moment, measure the feet and the pelvis
            foot_goal = {side: (ets[side] @ pose[effector[side]].inverted() @ pose[legs[side][2]]).translation
                         for side in legs}
            gap0 = {s: (pbs[legs[s][1]].tail - pbs[legs[s][2]].head).length for s in legs if s not in solved}
            kept = {b: pbs[b].matrix_basis.copy() for b in chain}
            try:
                for b in chain:
                    m = _basis(pbs[b]) @ Matrix.Translation(Vector(loc.get(b, (0.0, 0.0, 0.0)))) @ Quaternion(d[b]).to_matrix().to_4x4()
                    pbs[b].matrix_basis = m
                bpy.context.view_layer.update()
                errs = [(pbs[legs[s][2]].head - foot_goal[s]).length for s in legs]
                # a leg the rig plants with IK: the shin must actually reach the foot it carries
                # (relative to the gap the rig already has in its own animation at this frame)
                errs += [max(0.0, (pbs[legs[s][1]].tail - pbs[legs[s][2]].head).length - gap0[s]) for s in gap0]
                foot_err.append(max(errs) * scale)
                for s, (thigh, shin, foot) in legs.items():  # the knee must never bend the other way
                    ff = limb.front(pbs[foot].head, toe_pos(s, None), up, body_fwd)
                    if limb.reversed_knee(pbs[thigh].head, pbs[shin].head, pbs[foot].head, ff, knee_sign[s], thigh_len[s]):
                        reversed_at.append({"seconds": round(g["t"], 4), "leg": s})
                pelvis_err.append((pbs[pelvis].matrix.translation - targets[pelvis].translation).length * scale)
            finally:
                for b, m in kept.items():
                    pbs[b].matrix_basis = m
                bpy.context.view_layer.update()
            deltas.append(d)
            locations.append(loc)
    finally:
        for con in muted:
            con.mute = False
        scene.frame_set(saved)
    arms = {side: [g["arms"][side] for g in samples] for side in ("left", "right")}
    world_dir = mw.to_3x3() @ travel
    landed = {side: iter(range(1, len(plant_m[side]))) for side in plant_m}
    origin = _flat(pivot, up)
    falls = []
    for f in sched["footfalls"]:  # in the same form an agent can send back as payload.footfalls
        k = next(landed[f["foot"]])
        rel = _flat(ankles[f["foot"]][k], up) - origin
        falls.append({"foot": f["foot"], "at": {"forward": round(rel.dot(fwd) * scale, 5),
                                                "left": round(rel.dot(left) * scale, 5)},
                      "turn_deg": round(f["yaw"], 3), "lift_seconds": f["lift_seconds"],
                      "land_seconds": f["land_seconds"],
                      "position_world": [round(c, 5) for c in (mw @ plant_m[f["foot"]][k].translation)]})
    return {
        "times": times, "chain": chain, "rotation_modes": {b: pbs[b].rotation_mode for b in chain},
        "deltas": deltas, "locations": locations, "arms": arms, "end_seconds": end,
        "plan": {"pattern": plan["pattern"], "lead": plan["lead"], "steps": plan["steps"],
                 "distance": round(dist_world, 5), "direction_deg": round(plan["direction_deg"], 3),
                 "turn_deg": round(plan["yaw_end_deg"], 3), "step_seconds": round(step_seconds, 4),
                 "step_length": round(plan["advance"] * scale, 5), "target": target_label,
                 "direction_world": [round(c, 5) for c in world_dir.normalized()] if world_dir.length > 1e-9 else None,
                 "footfalls": falls},
        "report": {"legs_mode": modes, "travel_bone": root or pelvis,
                   "forward_world": [round(c, 6) for c in (mw.to_3x3() @ fwd).normalized()], "effectors": effector, "poles": poles,
                   "toe_points": {s: list(v) for s, v in toes.items()}, "foot_roll_deg": round(math.degrees(roll_max), 2),
                   "leg_length": round(leg_len * scale, 5), "max_foot_error": round(max(foot_err, default=0.0), 6),
                   "max_pelvis_error": round(max(pelvis_err, default=0.0), 6), "unreachable_keys": impossible,
                   "max_hips_drop": round(max(drop, default=0.0) * scale, 5),
                   "knee_reversed_keys": len(reversed_at), "knee_reversed_at": reversed_at[:10],
                   "knee_sign": knee_sign, "ik_legs_seeded": sorted(seeded),
                   "solve_seconds": round(time.time() - started, 2), "measured_on": "evaluated_pose"},
    }
