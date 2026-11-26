"""walk / run solver (schema 1.7; explicit footfalls 1.8; ground and contact 1.9; crossing and run 1.11): steps with
planted feet, on the evaluated scene. A run is the same footfalls with a flight between them: the body follows a
ballistic arc in the air and sinks as a foot lands (``gait.bounce_at``) and leans forward.

The step plan (footfalls, timing, body travel, sway, arm swing) comes from ``motionbridge_core.gait``; here it
becomes poses, as a layer over the body's own animation (ADR-010):

* **Footfalls.** Planned from an intent (``gait.plan_steps``) or given by the agent: "this ankle lands at
  (forward, left) from where the character stood, facing turn_deg, at land_seconds". Either way they are checked
  before anything is solved (``_check_footfalls``): a step longer than the legs allow, feet too close or twisted, a
  hip closing past its limit (a foot crossing too far) are refused with the footfall and the reason. A foot may
  cross in front of the other (schema 1.11): its swing curves forward around the standing foot, and the legs (thigh
  and shin capsules, as thick as the mesh) must never go through each other (``legs_collide``).
* **Travel.** The character's transform ``C(x, y, yaw)`` (forward, left, turning about the world's up
  through the pelvis) goes on the ``root`` bone when the pelvis has one above it (it then stays after the walk:
  the character ends where it walked to), otherwise on the pelvis.
* **Feet.** Each plant is the foot's own animated pose at the moment it lands, carried by ``C`` of that footfall;
  between plants the foot glides (smoothstep) and lifts (sine). FK legs are solved with the two-bone solver of
  grasp_object; legs the rig plants with IK (the Mimic) get their IK target moved, and the pole follows the body.
* **Hips height.** Per key, the pelvis goes down exactly as much as the legs need to reach the feet (plus a small
  crouch), smoothed so it never goes back up into a stretched leg: the walk's natural bob comes out of the geometry.
* **Ground (1.9).** Flat at the start height, heights given per footfall, or the top of scene objects
  (``ground.Ground``): the foot rises or drops by the ground's height under it, tilts with a slope (relative to the
  ground it stood on) and rests flat across an edge; a foot with no ground under it, off an edge, on too steep a slope
  or stepping higher than the legs allow is refused. The body rises with the feet. A swing steps up before it moves
  over (down after it), and over a surface it is raised exactly as much as its sole needs to clear the ground; more
  than MAX_LIFT is refused.
* **Contact (1.9).** The point of the foot that goes exactly over the footfall's place: the ankle, or the heel, ball
  or toe tip of the sole, measured on the foot's own mesh (``ground.foot_points``).
* Every key is verified by applying the pose for a moment and measuring the feet on the evaluated pose.
"""

from __future__ import annotations

import math
import time
from types import SimpleNamespace
from typing import Any

import bpy
from mathutils import Matrix, Quaternion, Vector
from mathutils.bvhtree import BVHTree

from ..vendor_core.motionbridge_core import gait
from ..vendor_core.motionbridge_core.errors import MBError
from ..vendor_core.motionbridge_core.look import key_times
from .grasp_solver import _two_bone
from . import ground as gnd_mod
from . import limb
from .hips_solver import _leg_mode
from .look_solver import _basis_q, _target_world
from .reach_layer import held_delta
from .rig_inspector import armature_object

LAYER = "MB_reach"
REACH_MARGIN = 0.985
KNEE_SOFT = 0.975  # schema 1.19: mid-walk, a leg reaches at most this much of its length (the knee never locks)
MAX_STRIDE = 1.6  # leg lengths between the ankles when a foot lands
MAX_RUN_STRIDE = 2.4  # leg lengths: running, the feet land farther apart
MIN_GAP = 0.5  # of the ankles' distance at the start: closer than this, the feet collide
MAX_FEET_ANGLE = 90.0  # degrees between the two feet
MAX_ADDUCTION = 30.0  # degrees the hip closes toward the midline (a foot crossing in front of the other)
MAX_BULGE = 0.5  # leg lengths a swing may curve forward to go around the standing foot
JUMP_FOLD = 0.15  # of the leg's reach: how much a leg folds in the middle of a jump's flight
MAX_JUMP_STRIDE = 3.5  # leg lengths between the ankles when a jump lands (the jump's own limit is gait's)
MAX_RISE = 0.5  # leg lengths of height between the two feet's ground
MAX_SLOPE = 30.0  # degrees
MAX_LIFT = 0.6  # leg lengths: the highest a swing may go to clear the ground
GROUND_TOL = 0.03  # leg lengths: a sole point this close to the ground rests on it
CLEARANCE = 0.01  # leg lengths: the least gap between a swinging sole and the ground
PROBE_ABOVE = 0.75  # leg lengths above the highest foot from where the ground is looked for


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


def _seg_dist(a0: Vector, a1: Vector, b0: Vector, b1: Vector) -> float:
    """Closest distance between two segments."""
    d1, d2, r = a1 - a0, b1 - b0, a0 - b0
    aa, ee, ff = d1.dot(d1), d2.dot(d2), d2.dot(r)
    if aa <= 1e-12 and ee <= 1e-12:
        return r.length
    if aa <= 1e-12:
        s_, t_ = 0.0, max(0.0, min(1.0, ff / ee))
    else:
        c = d1.dot(r)
        if ee <= 1e-12:
            s_, t_ = max(0.0, min(1.0, -c / aa)), 0.0
        else:
            bb = d1.dot(d2)
            den = aa * ee - bb * bb
            s_ = max(0.0, min(1.0, (bb * ff - c * ee) / den)) if den > 1e-12 else 0.0
            t_ = (bb * s_ + ff) / ee
            if t_ < 0.0:
                s_, t_ = max(0.0, min(1.0, -c / aa)), 0.0
            elif t_ > 1.0:
                s_, t_ = max(0.0, min(1.0, (bb - c) / aa)), 1.0
    return ((a0 + d1 * s_) - (b0 + d2 * t_)).length


def _limb_radius(arm, bone: str) -> float:
    """How thick a limb segment is: the median distance of the skin that follows this bone from its axis, at rest
    (the median, so a skirt or a pouch hanging from a thigh does not make the thigh fat)."""
    from .aim_solver import _deforming_meshes
    b = arm.data.bones[bone]
    head, tail = b.head_local, b.tail_local
    axis = (tail - head).normalized()
    to_arm = arm.matrix_world.inverted()
    dists = []
    for mesh in _deforming_meshes(arm):
        g = mesh.vertex_groups.get(bone)
        if g is None:
            continue
        m = to_arm @ mesh.matrix_world
        for v in mesh.data.vertices:
            if any(w.group == g.index and w.weight > 0.5 for w in v.groups):
                rel = m @ v.co - head
                along = rel.dot(axis)
                if 0.1 * b.length <= along <= 0.9 * b.length:
                    dists.append((rel - axis * along).length)
    dists.sort()
    return dists[len(dists) // 2] if dists else 0.0


def _skinned(arm, bone: str) -> bool:
    """Whether a mesh of this armature has vertices that mostly follow this bone (so its thickness can be measured)."""
    from .aim_solver import _deforming_meshes
    for mesh in _deforming_meshes(arm):
        g = mesh.vertex_groups.get(bone)
        if g is not None and sum(1 for v in mesh.data.vertices for w in v.groups if w.group == g.index and w.weight > 0.5) >= 8:
            return True
    return False


class LegSkin:
    """The legs' own surfaces, to tell legs that touch from legs that go through each other (schema 1.12).

    Each polygon of a deforming mesh whose vertices all mostly follow one leg belongs to that leg's thigh, shin or
    foot (the bone's subtree: a toe is foot). ``depths()`` measures, on the evaluated pose, how deep each segment of
    the left leg sinks into each segment of the right one (and back): the polygons that cross, and of their vertices
    the ones under the other surface, the deepest. Thigh with thigh is not measured (the inside of the thighs rubs)."""

    def __init__(self, arm, legs: dict[str, list[str]]) -> None:
        from .aim_solver import _deforming_meshes
        from .arm_solver import _dominant_groups
        bones = arm.data.bones
        self.seg_of: dict[str, tuple[str, int]] = {}
        for side, (thigh, shin, foot) in legs.items():
            for i, top in enumerate((thigh, shin, foot)):
                for b in [top] + [c.name for c in bones[top].children_recursive]:
                    self.seg_of[b] = (side, i)  # a deeper segment overwrites: the shin's subtree is shin, not thigh
        self.meshes = []
        for mo in _deforming_meshes(arm):
            dom = _dominant_groups(mo)
            owner = [self.seg_of.get(g) if g is not None else None for g in dom]
            polys = {"left": [], "right": []}
            for poly in mo.data.polygons:
                o = owner[poly.vertices[0]]
                if o is not None and all(owner[i] is not None and owner[i][0] == o[0] for i in poly.vertices):
                    polys[o[0]].append((list(poly.vertices), o[1]))
            if polys["left"] and polys["right"]:
                self.meshes.append((mo, len(dom), polys))
        self.ok = bool(self.meshes)

    def depths(self) -> dict[tuple[int, int], float]:
        """{(left segment, right segment): how deep they sink into each other} at the current pose (0..)."""
        dg = bpy.context.evaluated_depsgraph_get()
        verts = {"left": [], "right": []}
        polys = {"left": [], "right": []}
        segs = {"left": [], "right": []}
        for mo, nv, mpolys in self.meshes:
            ev = mo.evaluated_get(dg)
            me = ev.to_mesh()
            try:
                if len(me.vertices) != nv:
                    continue
                m = ev.matrix_world
                co = [m @ v.co for v in me.vertices]
                for side in ("left", "right"):
                    remap = {}
                    for idx, seg in mpolys[side]:
                        polys[side].append([remap.setdefault(i, len(verts[side]) + len(remap)) for i in idx])
                        segs[side].append(seg)
                    verts[side].extend(co[i] for i in sorted(remap, key=remap.get))
            finally:
                ev.to_mesh_clear()
        if not polys["left"] or not polys["right"]:
            return {}
        tree = {side: BVHTree.FromPolygons(verts[side], polys[side]) for side in ("left", "right")}
        out: dict[tuple[int, int], float] = {}
        for ia, ib in tree["left"].overlap(tree["right"]):
            pair = (segs["left"][ia], segs["right"][ib])
            if pair == (0, 0):
                continue
            deep = out.get(pair, 0.0)
            for side, poly_i, other in (("left", ia, "right"), ("right", ib, "left")):
                for vi in polys[side][poly_i]:
                    p_ = verts[side][vi]
                    loc, nrm, _i, dist = tree[other].find_nearest(p_)
                    if loc is not None and (p_ - loc).dot(nrm) < 0.0:  # under the other leg's surface
                        deep = max(deep, dist)
            out[pair] = deep
        return out


ROLL_SINK = 0.008  # leg lengths: the most any vertex of a foot may go below where the sole stood while the heel rolls


def _roll_limit(arm, foot: str, pivot: Vector, axis: Vector, up: Vector, leg_len: float, want: float) -> float:
    """The largest heel roll (radians, at most ``want``) that keeps every vertex of the foot out of the ground.

    Measured on the skin at the current (evaluated) pose: each vertex that mostly follows the foot or its toes moves
    with the foot's share of its weights as the foot turns about ``pivot`` (the toes stay flat). A foot whose toe tip
    is partly weighted to the foot would push it into the floor (linear skinning): the roll stops before that sinks
    more than ROLL_SINK leg lengths below the lowest point of the sole."""
    from .aim_solver import _deforming_meshes
    bones = arm.data.bones
    subtree = {foot} | {b.name for b in bones[foot].children_recursive}
    to_arm = arm.matrix_world.inverted()
    dg = bpy.context.evaluated_depsgraph_get()
    pts = []  # (position, share of the foot itself)
    for mo in _deforming_meshes(arm):
        groups = {g.index: g.name for g in mo.vertex_groups}
        ev = mo.evaluated_get(dg)
        me = ev.to_mesh()
        try:
            if len(me.vertices) != len(mo.data.vertices):
                continue
            m = to_arm @ ev.matrix_world
            for v, vo in zip(me.vertices, mo.data.vertices):
                ws = {groups.get(g.group): g.weight for g in vo.groups}
                top = max(ws.items(), key=lambda x: x[1], default=(None, 0.0))
                if top[0] in subtree and top[1] > 0.3:
                    pts.append((m @ v.co, ws.get(foot, 0.0) / max(1e-9, sum(ws.values()))))
        finally:
            ev.to_mesh_clear()
    if not pts:
        return want
    floor = min(p_.dot(up) for p_, _w in pts) - ROLL_SINK * leg_len

    def ok(angle: float) -> bool:
        rot = Quaternion(axis, angle).to_matrix()
        return all((p_ + (pivot + rot @ (p_ - pivot) - p_) * w).dot(up) >= floor for p_, w in pts if w > 1e-3)

    if ok(want):
        return want
    lo, hi = 0.0, want
    for _ in range(14):
        mid = 0.5 * (lo + hi)
        lo, hi = (mid, hi) if ok(mid) else (lo, mid)
    return lo


BULGE_POWER = 6  # the soft maximum that joins the bumps of a detour smoothly


def _bump(u: float, center: float) -> float:
    """A smooth bump that is 1 at ``center`` and 0 at both ends of the swing: sin(pi u^e)^2."""
    if u <= 0.0 or u >= 1.0:
        return 0.0
    e = math.log(0.5) / math.log(center)
    return math.sin(math.pi * u ** e) ** 2


def bulge_at(kernels: list[tuple[float, float]], u: float) -> float:
    """How far a detour goes at ``u`` of the swing: the bumps (amount, center) joined by a soft maximum (never below
    any of them, smooth where they meet)."""
    if not kernels:
        return 0.0
    tot = sum((a * _bump(u, c)) ** BULGE_POWER for a, c in kernels)
    return tot ** (1.0 / BULGE_POWER)


def _check_footfalls(sched: dict[str, Any], ankles: dict[str, list[Vector]], up: Vector, fwd: Vector,
                     leg_len: float, scale: float, custom: bool, base: dict[str, float] | None = None,
                     hip_at: Any = None, swing_clear: float = 0.0, leg_clear: float = 0.0,
                     max_stride: float = MAX_STRIDE, jump: bool | int = False,
                     toes: dict[str, list[Vector]] | None = None, foot_clear: float = 0.0,
                     bones_len: dict[str, tuple[float, float]] | None = None, lift: float = 0.0) -> dict[tuple[str, int], tuple[Vector, float]]:
    """Refuse footfalls no body can do, before solving anything (INVALID_PARAMETER with the footfall and reason).

    ``ankles``: per foot, where its ankle is at each plant (armature space). Checked when each foot lands, against
    where the other foot stands then, and along each swing: the step is not longer than MAX_STRIDE leg lengths, the
    feet are not closer than MIN_GAP of their distance at the start, the feet are not turned more than MAX_FEET_ANGLE
    apart, (``base``: the ground height under each foot at the start, when the ground is not flat) their ground is not
    more than MAX_RISE apart, and (``hips``: each leg's hip joint when its foot lands) the hip does not close more than
    MAX_ADDUCTION toward the midline. A foot may cross in front of the other (a catwalk step): when the swing would
    pass through the standing foot it curves around it (in front, or past whichever side needs the least), just
    enough to keep the legs apart, and only where the foot passes it: one bump per place the swing comes close
    (schema 1.13: two places, two bumps), each peaking there; the returned bulges ({(foot, plant): (direction,
    [(amount, center)])}) say how much and where: the offset at ``u`` of the swing is direction * bulge_at(...). ``jump``: both feet leave and land together, so each landing is
    checked against where the other foot lands (no stride, no swing past a standing foot)."""
    left = up.cross(fwd)
    gap0 = _flat(ankles["left"][0] - ankles["right"][0], up).length
    min_gap = MIN_GAP * gap0
    at = {side: 0 for side in ankles}  # current plant of each foot
    plants = sched["plants"]
    bulges: dict[tuple[str, int], tuple[Vector, list[tuple[float, float]]]] = {}
    together = (0 if jump is True else int(jump)) if jump is not False else None  # footfalls from here land together

    for i, f in enumerate(sched["footfalls"]):
        foot, o = f["foot"], gait.other(f["foot"])
        landing = together is not None and i >= together
        k_from, k_to, k_o = at[foot], at[foot] + 1, (len(ankles[o]) - 1 if landing else at[o])
        new, stand = ankles[foot][k_to], ankles[o][k_o]
        yaw_new, yaw_o = plants[foot][k_to]["yaw"], plants[o][k_o]["yaw"]
        field = f"payload.footfalls[{i}]" if custom else "payload"

        def refuse(reason: str, message: str, action: str, **extra: Any) -> None:
            raise MBError("INVALID_PARAMETER", message, dict({"field": field, "reason": reason, "footfall": i,
                                                              "foot": foot, "action": action}, **extra))

        if base is not None:
            rise = (base[foot] + plants[foot][k_to].get("z", 0.0)) - (base[o] + plants[o][k_o].get("z", 0.0))
            if abs(rise) > MAX_RISE * leg_len:
                refuse("step_too_high", "This step goes higher or lower than the legs allow.",
                       "use smaller steps in height (one stair at a time)", rise=round(rise * scale, 4),
                       max_rise=round(MAX_RISE * leg_len * scale, 4))
        dist = _flat(new - stand, up).length
        if dist > max_stride * leg_len and not landing:
            refuse("step_too_long", "This step is longer than the legs allow.",
                   "land the foot closer to the other one", distance=round(dist * scale, 4),
                   max_distance=round(max_stride * leg_len * scale, 4))
        ang = abs(gait._wrap(yaw_new - yaw_o))
        if ang > MAX_FEET_ANGLE:
            refuse("feet_twisted", "The feet would point too far apart.", "turn in smaller steps",
                   angle_deg=round(ang, 2), max_angle_deg=MAX_FEET_ANGLE)
        if hip_at is not None:
            # how far the hip closes toward the midline (frontal plane of the body, as the foot lands)
            hip = hip_at(foot, f["land_seconds"])
            side_v = Quaternion(up, math.radians(0.5 * (yaw_new + yaw_o))) @ left
            mid = -side_v if foot == "left" else side_v
            v = new - hip
            add = math.degrees(math.atan2(v.dot(mid), max(1e-9, -v.dot(up))))
            if add > MAX_ADDUCTION:
                refuse("hip_too_closed", "The foot would cross too far: the hip cannot close that much.",
                       "land the foot less across the other one", adduction_deg=round(add, 1),
                       max_adduction_deg=MAX_ADDUCTION)
        if dist < min_gap:
            refuse("feet_too_close", "The feet would land on top of each other.",
                   "leave room between the feet", distance=round(dist * scale, 4),
                   min_distance=round(min_gap * scale, 4))
        if landing:
            at[foot] = k_to
            continue
        # along the swing (the ankle glides from its last plant to the new one), curving forward around the standing
        # foot when it would pass through it: the least curve that keeps the shins apart (``swing_clear``: as thick
        # as both shins) and at least min_gap
        old = ankles[foot][k_from]
        ahead = Quaternion(up, math.radians(0.5 * (plants[foot][k_from]["yaw"] + yaw_new))) @ fwd
        path = _flat(new - old, up)
        across = up.cross(path).normalized() if path.length > 1e-9 else up.cross(ahead)

        t0_, t1_ = f["lift_seconds"], f["land_seconds"]
        need = max(min_gap, swing_clear)
        n_ = 20
        base_ = [old.lerp(new, gait._smooth(j / n_)) for j in range(n_ + 1)]
        feet_ = toes is not None and foot_clear > 0.0  # the feet too (ankle to the ball), not only the ankles
        if feet_:
            toe_base = [toes[foot][k_from].lerp(toes[foot][k_to], gait._smooth(j / n_)) for j in range(n_ + 1)]
            stand_toe = toes[o][k_o]
        hips_ = ([(hip_at(foot, t0_ + (t1_ - t0_) * j / n_), hip_at(o, t0_ + (t1_ - t0_) * j / n_)) for j in range(n_ + 1)]
                 if hip_at is not None and leg_clear > 0.0 else None)

        def lower_leg(side: str, hip: Vector, ank: Vector, toe: Vector | None) -> tuple[Vector, ...]:
            """From the lower half of the thigh to the ankle: the knee from the leg's two lengths, bent toward the
            front of the foot (a straight line from 40% down the leg when the lengths are not known)."""
            if bones_len is None:
                return hip + (ank - hip) * 0.4, ank
            l1, l2 = bones_len[side]
            v = ank - hip
            d = v.length
            if d < 1e-9:
                return hip, ank
            axis = v / d
            if d >= l1 + l2 - 1e-9:
                knee = hip + axis * l1
            else:
                x = (l1 * l1 - l2 * l2 + d * d) / (2.0 * d)
                y = math.sqrt(max(0.0, l1 * l1 - x * x))
                f_ = _flat((toe - ank) if toe is not None else fwd, up)
                perp = f_ - axis * f_.dot(axis)
                knee = hip + axis * x + (perp.normalized() * y if perp.length > 1e-9 else Vector())
            return hip + (knee - hip) * 0.5, knee, ank

        def clear_at(j: int, offset: Vector) -> float:
            """How close the swinging foot is to the standing one at sample j, in units of what each needs (>= 1 is
            clear): the ankles, and the lower legs (mid-thigh to ankle, straight-leg approximation) when the hips are
            known."""
            a = base_[j] + offset
            c = _flat(a - stand, up).length / need
            if hips_ is not None:
                hs, ho = hips_[j]
                rise = up * (lift * math.sin(math.pi * j / n_))  # the swinging foot is lifted
                ta = (toe_base[j] + offset + rise) if feet_ else None
                ls_ = lower_leg(foot, hs, a + rise, ta)
                lo_ = lower_leg(o, ho, stand, stand_toe if feet_ else None)
                segs_s = list(zip(ls_[:-1], ls_[1:]))
                segs_o = list(zip(lo_[:-1], lo_[1:]))
                c = min([c] + [_seg_dist(*x, *y) / leg_clear for x in segs_s for y in segs_o])
                if feet_:
                    a_ = a + rise
                    c = min([c, _seg_dist(a_, ta, stand, stand_toe) / foot_clear]
                            + [_seg_dist(a_, ta, *y) / foot_clear for y in segs_o]
                            + [_seg_dist(stand, stand_toe, *x) / foot_clear for x in segs_s])
            return c

        inner = range(1, n_)
        worst0 = min(clear_at(j, Vector()) for j in inner)
        best = None  # (largest offset, direction, kernels)
        if worst0 < 1.0:
            step_ = 0.02 * leg_len
            fine = [q / 40 for q in range(1, 40)]
            for direction in (ahead, across, -across):
                ks = []  # per sample, the least offset that clears it on its own
                for j in inner:
                    k = 0.0
                    while clear_at(j, direction * k) < 1.0 and k <= MAX_BULGE * leg_len:
                        k += step_
                    ks.append(k)
                if max(ks) > MAX_BULGE * leg_len:
                    continue
                kernels: list[tuple[float, float]] = []  # a bump where a sample is not yet covered, biggest first
                for k, j in sorted(zip(ks, inner), reverse=True):
                    if k > 0.0 and bulge_at(kernels, j / n_) < k - 1e-9:
                        kernels.append((k, min(0.9, max(0.1, j / n_))))
                grow = 1.0
                while (max(bulge_at(kernels, u) for u in fine) * grow <= MAX_BULGE * leg_len and min(
                        clear_at(j, direction * (grow * bulge_at(kernels, j / n_))) for j in inner) < 1.0):
                    grow += step_ / max(ks)
                kernels = [(a_ * grow, c_) for a_, c_ in kernels]
                peak = max(bulge_at(kernels, u) for u in fine)
                if peak <= MAX_BULGE * leg_len and (best is None or peak < best[0]):
                    best = (peak, direction, kernels)
            if best is None:
                refuse("swing_hits_foot", "On its way, the foot would pass through the other foot, even going around it.",
                       "step around it in two footfalls, or keep more room between the feet",
                       clearance=round(worst0, 3), needed=1.0)
            bulges[(foot, k_to)] = (best[1].normalized(), best[2])
        at[foot] = k_to
    return bulges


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
    # the toes stay flat on the ground while the heel rolls up over the toe joint (the foot hinges there)
    toe_bones = {}
    for side, (_t, _s, foot) in legs.items():
        tb, end_ = limb.toe_point(arm, foot)
        if end_ == "head" and bones[tb].parent is not None and bones[tb].parent.name == foot:
            toe_bones[side] = tb
    chain = movers + [b for leg in solved.values() for b in leg] + [b for leg in seeded.values() for b in leg[:2]]
    chain += [b for b in toe_bones.values() if b not in chain]
    reach = {side: (bones[s].head_local - bones[t].head_local).length + (bones[f].head_local - bones[s].head_local).length
             for side, (t, s, f) in legs.items()}
    for side, (t_, s_, f_) in legs.items():  # schema 1.19: an IK leg reaches with the shin's tail
        con_ = _ik_of(arm, s_)
        if con_ is not None and con_.use_tail and side not in solved:
            reach[side] = min(reach[side], (bones[s_].head_local - bones[t_].head_local).length + bones[s_].length)
    leg_len = sum(reach.values()) / 2
    up = (mw.inverted().to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized()
    fwd = Vector(request["forward"])
    fwd = (fwd - up * fwd.dot(up)).normalized()
    left = up.cross(fwd)

    muted = []
    keep = set(request.get("keep_layer_bones") or ())  # schema 1.17: what earlier walks hold stays on
    for b in chain:
        con = pbs[b].constraints.get(LAYER)
        if con is not None and not con.mute and b not in keep:
            con.mute = True
            muted.append(con)
    saved = scene.frame_current
    try:
        start = float(request["start_seconds"])
        _frame(scene, start)
        pivot = pbs[pelvis].head.copy()
        # the lean turns the body about the hip joints, so the hips stay over the feet (schema 1.19)
        hip_pivot = sum((pbs[leg[0]].head for leg in legs.values()), Vector()) / len(legs)
        rate = scene.render.fps / scene.render.fps_base
        swing_fraction = float(request["swing_fraction"])
        given = request.get("footfalls")
        running = request.get("gait") == "run"
        jumping = request.get("gait") == "jump"
        ground = request.get("ground", "flat")
        fpts, fpts_source = gnd_mod.foot_points(arm, legs, up, fwd)
        tol = GROUND_TOL * leg_len
        surface = gnd_mod.Ground(arm, list(request.get("ground_objects") or [])) if ground == "surface" else None
        base_h, base_n = {}, {}  # the ground under each foot at the start (height along up, normal)
        for side in ("left", "right"):
            fm = pbs[legs[side][2]].matrix
            base_h[side], base_n[side] = (fm @ fpts[side]["mid"]).dot(up), up.copy()
            if surface is not None:
                sole = {k: fm @ v for k, v in fpts[side].items()}
                placed = surface.place(sole, base_h[side] + PROBE_ABOVE * leg_len, up, tol)
                if placed is None:
                    raise MBError("INVALID_PARAMETER", f"There is no ground under the {side} foot at start_seconds.",
                                  {"field": "payload.ground_objects", "reason": "no_ground_under_foot", "foot": side,
                                   "footfall": None, "action": "list the object the character stands on"})
                base_h[side], base_n[side] = placed["height"], placed["normal"]
        start_soles = {side: {k: [round(c, 6) for c in mw @ (pbs[legs[side][2]].matrix @ v)]
                              for k, v in fpts[side].items()} for side in ("left", "right")}
        target_label, dist_world = None, 0.0
        if jumping:
            jcfg = request["jump"]
            dist_world = float(request.get("distance", 0.0))
            run_up = int(jcfg.get("run_up_steps", 0))
            g_jump = float(jcfg["gravity_per_leg"]) * leg_len
            step_seconds = 1.0 / float(request["steps_per_second"]) if run_up else float(jcfg["load_seconds"])

            def jump_plan(land_z: float) -> dict[str, Any]:
                """The jump from standing, or with a run-up (schema 1.13), landing land_z higher."""
                if run_up:
                    return gait.plan_run_jump(dist_world / scale, float(request.get("direction_deg", 0.0)),
                                              float(request.get("turn_deg", 0.0)), float(jcfg["height"]) * leg_len,
                                              leg_len, run_up, step_seconds, g_jump,
                                              float(jcfg["contact_fraction"]), int(jcfg["ramp_steps"]),
                                              float(request["max_turn_per_step_deg"]), land_z,
                                              float(jcfg["settle_seconds"]), jcfg.get("run_up_direction_deg"),
                                              jcfg.get("land_on", "both"), jcfg.get("take_off", "auto"),
                                              jcfg.get("gather_seconds"), jcfg.get("gather_stance_seconds"),
                                              float(jcfg.get("gather_keep", gait.GATHER_KEEP)))
                gait.jump_flight(float(jcfg["height"]) * leg_len, land_z, g_jump, leg_len)  # refuse before planning
                return gait.plan_jump(dist_world / scale, float(request.get("direction_deg", 0.0)),
                                      float(request.get("turn_deg", 0.0)), float(jcfg["height"]) * leg_len, leg_len,
                                      jcfg.get("land_on", "both"), jcfg.get("take_off", "auto"))

            plan = jump_plan(0.0)
        elif given:
            # explicit footfalls: "this ankle lands here (from where the character stood), facing this way, then"
            step_seconds = 1.0 / float(request["steps_per_second"])
            ftimes = gait.footfall_times(given, start, step_seconds, swing_fraction, running)
            origin = _flat(pivot, up)
            yaw_now = {"left": 0.0, "right": 0.0}
            falls_xy = []
            for i, (f, (lift, land)) in enumerate(zip(given, ftimes)):
                foot = f["foot"]
                yaw = float(f["turn_deg"]) if f.get("turn_deg") is not None else yaw_now[foot]
                yaw_now[foot] = yaw
                contact = f.get("contact") or "ankle"
                z = 0.0
                if f.get("point") is not None:
                    pt = mw.inverted() @ Vector(f["point"])
                    goal = _flat(pt, up)
                    if ground == "given":
                        z = pt.dot(up) - base_h[foot]
                else:
                    at_ = f.get("at") or {}
                    goal = origin + (fwd * float(at_.get("forward", 0.0)) + left * float(at_.get("left", 0.0))) / scale
                    if ground == "given":
                        z = float(at_.get("up", 0.0)) / scale
                _frame(scene, land)
                # the animation's contact point when it lands, before moving
                cpt = pbs[legs[foot][2]].matrix @ fpts[foot][contact]
                turned = Quaternion(up, math.radians(yaw)) @ (cpt - pivot)
                rhs = _flat(goal - pivot - turned, up)
                falls_xy.append({"foot": foot, "x": rhs.dot(fwd), "y": rhs.dot(left), "yaw": yaw, "z": z,
                                 "contact": contact, "land_seconds": land, "swing_seconds": land - lift})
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
                                   lead=request.get("lead", "auto"),
                                   ramp=int(request["run"].get("ramp_steps", 0)) if running else 0,
                                   contact=float(request["run"]["contact_fraction"]) if running else None)
            if request.get("duration_seconds"):
                step_seconds = float(request["duration_seconds"]) / (plan["steps"] + swing_fraction)
            else:
                step_seconds = 1.0 / float(request["steps_per_second"])
        run_cfg = None
        if running:  # gravity in scene units: the leg is taken as LEG_METERS
            run_cfg = {"gravity": float(request["run"]["gravity_per_leg"]) * leg_len,
                       "compress": float(request["run"]["compress"]) * leg_len}
        if jumping:
            run_cfg = {"gravity": g_jump, "compress": float(jcfg["crouch_depth"]) * leg_len}

            def jump_sched(plan_: dict[str, Any], land_z: float) -> dict[str, Any]:
                if run_up:
                    return gait.run_jump_schedule(plan_, start, step_seconds, float(jcfg["contact_fraction"]), g_jump,
                                                  float(jcfg["compress"]) * leg_len, run_cfg["compress"],
                                                  float(jcfg["settle_seconds"]), land_z, leg_len)
                return gait.jump_schedule(plan_, start, step_seconds, float(jcfg["settle_seconds"]), g_jump,
                                          run_cfg["compress"], land_z, leg_len)

            sched = jump_sched(plan, 0.0)
        else:
            sched = gait.schedule(plan, start, step_seconds, swing_fraction, run_cfg)
        end = sched["end_seconds"]
        times = key_times(start, end, rate, int(request["sample_step_frames"]))
        travel = Quaternion(up, math.radians(plan["direction_deg"])) @ fwd

        def C(x: float, y: float, yaw: float, z: float = 0.0) -> Matrix:
            return (Matrix.Translation(pivot + fwd * x + left * y + up * z)
                    @ Quaternion(up, math.radians(yaw)).to_matrix().to_4x4() @ Matrix.Translation(-pivot))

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
        soles: dict[str, list[dict[str, Vector]]] = {}  # the sole points (and the ankle) at each plant
        info: dict[tuple[str, int], dict[str, Any]] = {}  # per plant: footfall index, contact, slope, edge

        def add_plant(side: str, c: Matrix) -> None:
            plant_m[side].append(c @ pbs[effector[side]].matrix)
            tb, end_ = toes[side]
            # the heel rolls up over the toe joint; a foot without a toe bone over the tip of its sole (measured on
            # the mesh), or over the end of its bone when there is no mesh to measure
            if side in toe_bones or fpts_source[side] == "bones":
                pivots[side].append(c @ (pbs[tb].head if end_ == "head" else pbs[tb].tail))
            else:
                pivots[side].append(c @ (pbs[legs[side][2]].matrix @ fpts[side]["toe"]))
            ankles[side].append(c @ pbs[legs[side][2]].head)
            fm = c @ pbs[legs[side][2]].matrix
            soles[side].append({k: fm @ v for k, v in fpts[side].items()})

        height_now: dict[str, float] = {}

        def place_all() -> None:
            """Each footfall's plant on the ground (its height, slope and edge measured on the surface)."""
            _frame(scene, start)
            for side in ("left", "right"):
                plant_m[side], pivots[side], ankles[side], soles[side] = [], [], [], []
                add_plant(side, Matrix.Identity(4))
            height_now.clear()
            height_now.update(base_h)
            count = {"left": 0, "right": 0}
            for i, f in enumerate(sched["footfalls"]):
                side = f["foot"]
                count[side] += 1
                k = count[side]
                pl = sched["plants"][side][k]
                field = f"payload.footfalls[{i}]" if given else "payload"
                _frame(scene, pl["t"])
                fm0 = C(pl["x"], pl["y"], pl["yaw"]) @ pbs[legs[side][2]].matrix
                pts = {n: fm0 @ v for n, v in fpts[side].items()}
                contact = f.get("contact") or "ankle"
                target = _flat(pts[contact], up)
                z, G, slope, edge = float(f.get("z", 0.0)), Matrix.Identity(4), 0.0, False
                if surface is not None:
                    placed = surface.place(pts, max(height_now.values()) + PROBE_ABOVE * leg_len, up, tol)

                    def refuse(reason: str, message: str, action: str, **extra: Any) -> None:
                        raise MBError("INVALID_PARAMETER", message, dict({"field": field, "reason": reason, "footfall": i,
                                                                          "foot": side, "action": action}, **extra))

                    if placed is None:
                        refuse("no_ground_under_foot", "There is no ground under this footfall.",
                               "land the foot on one of ground_objects")
                    if len(placed["supported"]) < 2:
                        refuse("foot_off_edge", "The foot would hang off an edge: less than two of heel, middle and ball "
                               "would rest on the ground.", "move the foot fully onto the step, or fully off it",
                               supported=placed["supported"])
                    slope = gnd_mod.slope_deg(placed["normal"], up)
                    if slope > MAX_SLOPE:
                        refuse("slope_too_steep", "The ground under this footfall is too steep to stand on.",
                               "walk on a gentler part", slope_deg=round(slope, 2), max_slope_deg=MAX_SLOPE)
                    edge = placed["edge"]
                    z = placed["height"] - base_h[side]
                    height_now[side] = placed["height"]
                    n = placed["normal"]
                    g1 = gnd_mod.tilt(base_n[side], n, pts["mid"] + up * z)
                    e = target - _flat(g1 @ (pts[contact] + up * z), up)  # the tilt must not move the contact point
                    G = Matrix.Translation(e - up * (e.dot(n) / n.dot(up))) @ g1  # slide along the ground's plane
                pl["z"] = z
                f["z"] = z
                info[(side, k)] = {"footfall": i, "contact": contact, "slope_deg": slope, "edge": edge}
                add_plant(side, G @ C(pl["x"], pl["y"], pl["yaw"], z))

        place_all()
        if jumping and surface is not None:
            # the jump's flight depends on how high it lands: plan again with the landing's height, place again
            land_z = sum(sched["plants"][s_][-1]["z"] for s_ in ("left", "right")) / 2.0
            if abs(land_z) > 1e-6 * leg_len:
                plan = jump_plan(land_z)
                sched = jump_sched(plan, land_z)
                place_all()
                land_z2 = sum(sched["plants"][s_][-1]["z"] for s_ in ("left", "right")) / 2.0
                if abs(land_z2 - land_z) > 0.01 * leg_len:  # the run-up moved the landing onto other ground
                    plan = jump_plan(land_z2)
                    sched = jump_sched(plan, land_z2)
                    place_all()
                end = sched["end_seconds"]
                times = key_times(start, end, rate, int(request["sample_step_frames"]))
        samples = gait.sample(sched, times)
        _frame(scene, start)
        hip0 = {side: pbs[legs[side][0]].head.copy() for side in legs}

        def hip_at(side: str, t: float) -> Vector:
            """A hip joint at a time, carried by the body (its place in the body as at the start)."""
            b_ = gait.body_at(sched, t)
            return C(b_["x"], b_["y"], b_["yaw"], b_.get("z", 0.0)) @ hip0[side]
        measured = {s_: all(_skinned(arm, b) for b in legs[s_][:2]) for s_ in legs}
        leg_r = {s_: (_limb_radius(arm, legs[s_][0]), _limb_radius(arm, legs[s_][1])) if measured[s_] else (0.0, 0.0)
                 for s_ in legs}
        foot_r = {s_: _limb_radius(arm, legs[s_][2]) if measured[s_] else 0.0 for s_ in legs}
        skin = LegSkin(arm, legs) if measured["left"] and measured["right"] else None
        if skin is not None and not skin.ok:
            skin = None
        skin0 = skin.depths() if skin is not None else {}  # what already sinks in the character's own stance
        skin_checks = 0

        def leg_limit(ia: int, ib: int, d0: float) -> float:
            """Closer than this, two leg segments go through each other: half their measured thicknesses sunk into one
            another (legs may touch and rub; legs that already touch in the character's stance: half their start
            distance); without a mesh to measure, only segments that nearly meet (a quarter of their start distance)."""
            if measured["left"] and measured["right"]:
                r_sum = leg_r["left"][ia] + leg_r["right"][ib]
                return 0.5 * r_sum if d0 > r_sum else 0.5 * min(d0, r_sum)
            return 0.25 * d0
        bulges = _check_footfalls(sched, ankles, up, fwd, leg_len, scale, bool(given),
                                  None if ground == "flat" else base_h, hip_at,
                                  1.05 * (leg_r["left"][1] + leg_r["right"][1]),
                                  0.6 * (leg_r["left"][1] + leg_r["right"][1]) if measured["left"] and measured["right"]
                                  else 0.3 * _flat(ankles["left"][0] - ankles["right"][0], up).length,
                                  MAX_RUN_STRIDE if (running or jumping) else MAX_STRIDE,
                                  (plan.get("together_from", 0) if jumping else False),
                                  pivots if skin is not None else None,
                                  0.8 * (min(foot_r.values()) + min(leg_r["left"][1], leg_r["right"][1])),
                                  {s_: ((bones[legs[s_][1]].head_local - bones[legs[s_][0]].head_local).length,
                                        (bones[legs[s_][2]].head_local - bones[legs[s_][1]].head_local).length)
                                   for s_ in legs}, float(request["lift"]) * leg_len)
        # which way each knee bends in this rig, read once at the start of the walk
        _frame(scene, start)
        # the legs' thickness (measured on the mesh) and how far apart their segments are at the start
        def leg_segments() -> dict[str, tuple[tuple[Vector, Vector], ...]]:
            """thigh, shin and foot (ankle to the ball) of each leg at the evaluated pose."""
            return {s: ((pbs[legs[s][0]].head.copy(), pbs[legs[s][1]].head.copy()),
                        (pbs[legs[s][1]].head.copy(), pbs[legs[s][2]].head.copy()),
                        (pbs[legs[s][2]].head.copy(), toe_pos(s, None))) for s in legs}

        seg0 = leg_segments()
        # shin with shin and shin with thigh (thighs may rub at the top; crossing too far is hip_too_closed); with a
        # mesh, the feet too, and the skin decides (the capsules only say where to look)
        pair_list = ((1, 1), (0, 1), (1, 0)) + (((2, 2), (2, 1), (1, 2), (2, 0), (0, 2)) if skin is not None else ())
        leg_pairs0 = {(ia, ib): _seg_dist(*seg0["left"][ia], *seg0["right"][ib]) for ia, ib in pair_list}
        seg_r = {s_: (leg_r[s_][0], leg_r[s_][1], foot_r[s_]) for s_ in legs}
        thigh_len = {s: (bones[legs[s][1]].head_local - bones[legs[s][0]].head_local).length for s in legs}
        knee_sign = {}
        for side, (thigh, shin, foot) in legs.items():
            ff = limb.front(pbs[foot].head, toe_pos(side, None), up, fwd)
            knee_sign[side] = limb.knee_sign(pbs[thigh].head, pbs[shin].head, pbs[foot].head, ff, thigh_len[side])

        lift_h = float(request["lift"]) * leg_len
        _frame(scene, start)
        eff_to_ankle = {side: pbs[effector[side]].matrix.inverted() @ Matrix.Translation(pbs[legs[side][2]].head)
                        for side in legs}
        tuck_h = float(request["jump"]["tuck"]) * leg_len if jumping else 0.0
        sway_h = float(request["sway"]) * leg_len
        crouch = float(request["crouch"]) * leg_len
        T = step_seconds

        # heel-off: in the last half step before a foot lifts, its heel rolls up over the ball (the leg stays
        # long without the hips dropping); in the air the foot comes back flat for the landing. How far it rolls
        # depends on how far that step goes forward along the foot (none for a side-step, a step back or a turn).
        roll_full = math.radians(float(request["foot_roll_deg"]))
        # how far each heel may roll before the skin of the foot goes into the ground (measured at the start)
        _frame(scene, start)
        roll_cap = {side: _roll_limit(arm, legs[side][2], pivots[side][0], left, up, leg_len, roll_full)
                    for side in ("left", "right")}
        for side in ("left", "right"):
            for sw in sched["swings"][side]:
                a, b = ankles[side][sw["from"]], ankles[side][sw["to"]]
                foot_fwd = Quaternion(up, math.radians(sched["plants"][side][sw["from"]]["yaw"])) @ fwd
                ahead_ = _flat(b - a, up).dot(foot_fwd)
                sw["roll"] = roll_cap[side] * max(0.0, min(1.0, ahead_ / leg_len))
        roll_max = max([sw["roll"] for side in sched["swings"] for sw in sched["swings"][side]], default=0.0)
        roll_lead = 0.5 * T
        for side in ("left", "right"):  # the heel rolls up within the foot's time on the ground (a run's is short)
            for sw in sched["swings"][side]:
                planted_at = sched["plants"][side][sw["from"]]["t"]
                sw["roll_lead"] = max(1e-3, min(roll_lead, 0.6 * (sw["lift"] - planted_at)))

        def rolled(side: str, k: int, angle: float) -> Matrix:
            if angle <= 1e-9:
                return plant_m[side][k]
            yaw = sched["plants"][side][k]["yaw"]
            axis = Quaternion(up, math.radians(yaw)) @ left
            p = pivots[side][k]
            return (Matrix.Translation(p) @ Quaternion(axis, angle).to_matrix().to_4x4() @ Matrix.Translation(-p)
                    @ plant_m[side][k])

        def swing_m(side: str, sw: dict[str, Any], u: float, clear: float, roll: bool = True) -> Matrix:
            """The effector in the air at ``u`` of a swing: glides (smoothstep), changes height early stepping up and
            late stepping down, and lifts ``clear`` at the middle."""
            bl = gait._smooth(u)
            m = _lerp_matrix(rolled(side, sw["from"], sw["roll"] if roll else 0.0), plant_m[side][sw["to"]], bl)
            za, zb = sched["plants"][side][sw["from"]].get("z", 0.0), sched["plants"][side][sw["to"]].get("z", 0.0)
            vert = (zb - za) * (gait.swing_rise(u, zb - za) - bl)
            bv, bk = bulges.get((side, sw["to"]), (Vector(), []))
            bulge = bv * bulge_at(bk, u)  # around the standing foot, only where it passes it
            if jumping and sw["land"] >= sched["jump"]["land"] - 1e-9:  # the jump's own flight: the body carries
                # the feet (they turn with it), and they come up under it (tuck)
                def cb_(t: float) -> Matrix:
                    b_ = gait.body_at(sched, t)
                    return C(b_["x"], b_["y"], b_["yaw"], b_["z"])

                t_ = sw["lift"] + u * (sw["land"] - sw["lift"])
                now = cb_(t_)
                m0 = now @ cb_(sw["lift"]).inverted() @ rolled(side, sw["from"], sw["roll"] if roll else 0.0)
                m1 = now @ cb_(sw["land"]).inverted() @ plant_m[side][sw["to"]]
                m = _lerp_matrix(m0, m1, bl)
                # schema 1.14: the leg folds in the air (the foot comes in toward the hip), so the take-off's stretched
                # leg does not pull the hips down through the flight
                w = math.sin(math.pi * u)
                hip = hip_at(side, t_)
                v = (m @ eff_to_ankle[side]).translation - hip  # the ankle, wherever the rig's foot control is
                r_max = REACH_MARGIN * reach[side] * (1.0 - JUMP_FOLD * w)
                pull = (v * (r_max / v.length) - v) * w if v.length > r_max else Vector()
                return Matrix.Translation(up * (tuck_h * w) + pull) @ m
            return Matrix.Translation(up * (clear * math.sin(math.pi * u) + vert) + bulge) @ m

        # over a surface, each swing goes exactly as high as its sole needs to clear the ground (at least lift)
        for side in ("left", "right"):
            for sw in sched["swings"][side]:
                sw["clear"] = lift_h
                if surface is None:
                    continue
                inv = plant_m[side][sw["to"]].inverted()
                rel = [inv @ soles[side][sw["to"]][n] for n in gnd_mod.SOLE_POINTS]
                top = max(height_now.values()) + PROBE_ABOVE * leg_len
                extra = 0.0
                for j in range(1, 20):
                    u = j / 20
                    m = swing_m(side, sw, u, lift_h)
                    m_flat = swing_m(side, sw, u, lift_h, roll=False)  # the toes stay flat while the heel rolls
                    for name, r in zip(gnd_mod.SOLE_POINTS, rel):
                        p_ = (m_flat if name == "toe" and side in toe_bones else m) @ r
                        hit = surface.probe(p_, top, up)
                        if hit is not None:
                            gap = p_.dot(up) - hit[0] - CLEARANCE * leg_len
                            if gap < 0 and -gap / math.sin(math.pi * u) > extra:
                                extra = -gap / math.sin(math.pi * u)
                                sw["raised_by"] = {"point": name, "u": u}
                sw["clear"] = lift_h + extra
                if sw["clear"] > MAX_LIFT * leg_len + 1e-9:
                    i = info[(side, sw["to"])]["footfall"]
                    raise MBError("INVALID_PARAMETER", "On its way, the foot would go through the ground, even lifted "
                                  "as high as a step allows.",
                                  {"field": f"payload.footfalls[{i}]" if given else "payload",
                                   "reason": "swing_hits_ground", "footfall": i, "foot": side,
                                   "lift_needed": round(sw["clear"] * scale, 4),
                                   "max_lift": round(MAX_LIFT * leg_len * scale, 4),
                                   "action": "add a footfall on the obstacle, or go around it"})

        def effector_target(side: str, g: dict[str, Any], roll: bool = True) -> Matrix:
            f = g["feet"][side]
            if f["planted"]:
                nxt = [sw for sw in sched["swings"][side] if sw["lift"] > g["t"] - 1e-9]
                lead = nxt[0]["roll_lead"] if nxt else roll_lead
                angle = nxt[0]["roll"] * gait._smooth((g["t"] - (nxt[0]["lift"] - lead)) / lead) if nxt else 0.0
                return rolled(side, f["from"], angle if roll else 0.0)
            sw = next(sw for sw in sched["swings"][side] if sw["to"] == f["to"])
            return swing_m(side, sw, f["u"], sw["clear"], roll)

        lean = math.radians(float(request["run"]["lean_deg"]) if running else float(request.get("lean_deg", 0.0)))
        full_speed = plan["advance"] / T if plan["advance"] > 1e-9 else 0.0

        def speed_w(t: float) -> float:
            """0..1: how fast the body goes at t, of the run's full speed (it leans as much as it is running)."""
            if full_speed <= 0.0:
                return 0.0
            h = 0.25 * T
            a_, b_ = gait.body_at(sched, max(start, t - h)), gait.body_at(sched, min(end, t + h))
            v_ = math.hypot(b_["x"] - a_["x"], b_["y"] - a_["y"]) / max(1e-9, min(end, t + h) - max(start, t - h))
            return min(1.0, v_ / full_speed)

        def body_x(g: dict[str, Any], drop: float) -> tuple[Matrix, Matrix]:
            b = g["body"]
            cb = C(b["x"], b["y"], b["yaw"], b.get("z", 0.0))
            side_v = Quaternion(up, math.radians(b["yaw"])) @ left
            xp = Matrix.Translation(side_v * (sway_h * b["sway"]) - up * drop) @ cb
            if lean > 0.0:  # the body leans forward from the hips, as much as it is going at full speed
                w = gait._smooth(speed_w(g["t"])) * gait._smooth((g["t"] - start) / (0.5 * T)) * gait._smooth((end - g["t"]) / (0.5 * T))
                hp = xp @ hip_pivot
                xp = (Matrix.Translation(hp) @ Quaternion(side_v, lean * w).to_matrix().to_4x4()
                      @ Matrix.Translation(-hp) @ xp)
            return cb, xp

        # pass 1: how low the hips must go at each key for the legs to reach
        need, impossible = [], 0
        for g in samples:
            _frame(scene, g["t"])
            pose = {n: pbs[n].matrix.copy() for n in {pelvis, *effector.values()} | {x for leg in legs.values() for x in leg}}
            _cb, xp = body_x(g, 0.0)
            worst = 0.0
            mid = gait._smooth((g["t"] - start) / (0.5 * T)) * gait._smooth((end - g["t"]) / (0.5 * T))
            for side, (thigh, _shin, foot) in legs.items():
                et = effector_target(side, g)
                foot_t = (et @ pose[effector[side]].inverted() @ pose[foot]).translation
                standing = (pose[thigh].translation - pose[foot].translation).length
                soft = min(standing, KNEE_SOFT * reach[side])
                d, bad = _drop_needed((xp @ pose[thigh]).translation, foot_t, reach[side], up,
                                      standing * (1.0 - mid) + soft * mid)
                impossible += bad
                worst = max(worst, d)
            need.append(worst)
        drop = _smooth_floor(need, times, T / 4)
        for i, t in enumerate(times):  # the crouch comes in during the weight shift and goes out as the body settles
            w = gait._smooth((t - start) / (0.5 * T)) * gait._smooth((end - t) / (0.5 * T))
            edge = gait._smooth((t - start) / (0.25 * T)) * gait._smooth((end - t) / (0.25 * T))
            if jumping and sched["jump"]["lift"] < t < sched["jump"]["land"]:
                # schema 1.14: in a jump's flight the legs are folded: neither the crouch (knees never locked) nor
                # the take-off's smoothing holds the hips down at the top of the arc, only what the legs need
                w *= 1.0 - math.sin(math.pi * (t - sched["jump"]["lift"]) / sched["jump"]["flight"])
                edge *= 1.0 - math.sin(math.pi * (t - sched["jump"]["lift"]) / sched["jump"]["flight"])
            # the smoothing must not lower the hips before anything moves (never below what the legs need)
            drop[i] = max(drop[i] * edge, need[i], crouch * w)

        # pass 2: the deltas, verified on the evaluated pose
        model_rest = {b.name: b.matrix_local.copy() for b in bones}
        model_rest_inv = {b.name: b.matrix_local.inverted() for b in bones}
        deltas, locations = [], []
        foot_err, pelvis_err, reversed_at = [], [], []
        knee_prev: dict[str, Any] = {}
        knee_step: list[tuple[float, float, str]] = []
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
                        d[b] = list(held_delta(arm, b, scene.frame_current + scene.frame_subframe)[0]) if b in keep \
                            else [1.0, 0.0, 0.0, 0.0]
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
            for side, tb in toe_bones.items():
                # the toe keeps the turn the foot would have without the heel roll (it stays flat), about its joint
                carry = ets[side] @ pose[effector[side]].inverted()
                flat_carry = effector_target(side, g, roll=False) @ pose[effector[side]].inverted()
                foot_new = carry @ pose[legs[side][2]]
                want = (flat_carry @ pose[tb]).to_3x3().normalized().to_quaternion()
                parent_q = (foot_new @ _rest_rel(bones[tb])).to_3x3().normalized().to_quaternion()
                d[tb] = list(_basis_q(pbs[tb]).inverted() @ (parent_q.inverted() @ want))
            # verify: apply for a moment, measure the feet and the pelvis
            foot_goal = {side: (ets[side] @ pose[effector[side]].inverted() @ pose[legs[side][2]]).translation
                         for side in legs}
            gap0 = {s: (pbs[legs[s][1]].tail - pbs[legs[s][2]].head).length for s in legs if s not in solved}
            kept = {b: pbs[b].matrix_basis.copy() for b in chain}
            # the deltas replace what earlier walks hold (schema 1.17): measure without that layer, or it counts twice
            held_off = [pbs[b].constraints[LAYER] for b in chain if b in keep and pbs[b].constraints.get(LAYER) is not None
                        and not pbs[b].constraints[LAYER].mute]
            for con in held_off:
                con.mute = True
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
                segs = leg_segments()
                names = ("thigh", "shin", "foot")

                def collide(ia: int, ib: int, **extra: Any) -> None:
                    later = [f for f in sched["footfalls"] if f["lift_seconds"] <= g["t"] + 1e-9]
                    fi = sched["footfalls"].index(later[-1]) if later else 0
                    raise MBError("INVALID_PARAMETER", "The legs would go through each other.",
                                  dict({"field": f"payload.footfalls[{fi}]" if given else "payload",
                                        "reason": "legs_collide", "footfall": fi, "seconds": round(g["t"], 4),
                                        "parts": [names[ia] + ".left", names[ib] + ".right"],
                                        "action": "cross the feet less, or keep them apart longer"}, **extra))

                near = []
                for (ia, ib), d0 in leg_pairs0.items():  # the legs never go through each other
                    dist = _seg_dist(*segs["left"][ia], *segs["right"][ib])
                    if skin is None:
                        if dist < leg_limit(ia, ib, d0):
                            collide(ia, ib, distance=round(dist * scale, 4), measured_on="bones")
                    elif dist < 1.25 * (seg_r["left"][ia] + seg_r["right"][ib]):
                        near.append((ia, ib))
                if near:  # close enough to touch: the skin says whether they only touch or go through
                    skin_checks += 1
                    for (ia, ib), deep in skin.depths().items():
                        limit = 0.5 * min(seg_r["left"][ia], seg_r["right"][ib])
                        if deep - skin0.get((ia, ib), 0.0) > limit:
                            collide(ia, ib, depth=round(deep * scale, 5), max_depth=round(limit * scale, 5),
                                    measured_on="mesh")
                for s, (thigh, shin, foot) in legs.items():  # the knee's turn per frame, relative to the thigh
                    rel_q = pbs[thigh].matrix.to_quaternion().inverted() @ pbs[shin].matrix.to_quaternion()
                    if s in knee_prev:
                        dq = knee_prev[s][1].rotation_difference(rel_q).angle
                        frames_ = max(1.0, (g["t"] - knee_prev[s][0]) * rate)
                        knee_step.append((math.degrees(min(dq, 2 * math.pi - dq)) / frames_, round(g["t"], 4), s))
                    knee_prev[s] = (g["t"], rel_q)
                for s, (thigh, shin, foot) in legs.items():  # the knee must never bend the other way
                    ff = limb.front(pbs[foot].head, toe_pos(s, None), up, body_fwd)
                    if limb.reversed_knee(pbs[thigh].head, pbs[shin].head, pbs[foot].head, ff, knee_sign[s], thigh_len[s]):
                        reversed_at.append({"seconds": round(g["t"], 4), "leg": s})
                pelvis_err.append((pbs[pelvis].matrix.translation - targets[pelvis].translation).length * scale)
            finally:
                for b, m in kept.items():
                    pbs[b].matrix_basis = m
                for con in held_off:
                    con.mute = False
                bpy.context.view_layer.update()
            deltas.append(d)
            locations.append(loc)
    finally:
        for con in muted:
            con.mute = False
        scene.frame_set(saved)
    arms = {side: [g["arms"][side] for g in samples] for side in ("left", "right")}
    flights = [sched["jump"]["flight"]] if jumping else []  # how long both feet are in the air between footfalls
    for f_ in sched["footfalls"]:
        other_land = [x["land_seconds"] for x in sched["footfalls"] if x["foot"] != f_["foot"]
                      and x["land_seconds"] > f_["lift_seconds"] and x["lift_seconds"] < f_["lift_seconds"]]
        if other_land:
            flights.append(min(other_land) - f_["lift_seconds"])
    world_dir = mw.to_3x3() @ travel
    landed = {side: iter(range(1, len(plant_m[side]))) for side in plant_m}
    origin = _flat(pivot, up)
    falls = []
    swing_of = {(side, sw["to"]): sw for side in sched["swings"] for sw in sched["swings"][side]}
    slopes, rises = [0.0], [0.0]
    for f in sched["footfalls"]:  # in the same form an agent can send back as payload.footfalls
        k = next(landed[f["foot"]])
        inf = info[(f["foot"], k)]
        rel = _flat(soles[f["foot"]][k][inf["contact"]], up) - origin
        at = {"forward": round(rel.dot(fwd) * scale, 5), "left": round(rel.dot(left) * scale, 5)}
        z = sched["plants"][f["foot"]][k].get("z", 0.0)
        if ground == "given":
            at["up"] = round(z * scale, 5)
        entry = {"foot": f["foot"], "at": at, "contact": inf["contact"],
                 "turn_deg": round(f["yaw"], 3), "lift_seconds": f["lift_seconds"],
                 "land_seconds": f["land_seconds"],
                 "swing_lift": round(swing_of[(f["foot"], k)]["clear"] * scale, 5),
                 **({"swing_raised_by": swing_of[(f["foot"], k)]["raised_by"]} if "raised_by" in swing_of[(f["foot"], k)] else {}),
                 "position_world": [round(c, 5) for c in (mw @ plant_m[f["foot"]][k].translation)]}
        if ground != "flat":
            entry["ground"] = {"height": round(z * scale, 5), "slope_deg": round(inf["slope_deg"], 2),
                               "edge": inf["edge"]}
        slopes.append(inf["slope_deg"])
        rises.append(abs(z))
        falls.append(entry)
    return {
        "times": times, "chain": chain, "rotation_modes": {b: pbs[b].rotation_mode for b in chain},
        "deltas": deltas, "locations": locations, "arms": arms, "end_seconds": end,
        "plan": {"pattern": plan["pattern"], "lead": plan["lead"], "steps": plan["steps"],
                 "distance": round(plan["distance"] * scale if jumping else dist_world, 5), "direction_deg": round(plan["direction_deg"], 3),
                 "turn_deg": round(plan["yaw_end_deg"], 3), "step_seconds": round(step_seconds, 4),
                 "step_length": round(plan["advance"] * scale, 5), "target": target_label,
                 "direction_world": [round(c, 5) for c in world_dir.normalized()] if world_dir.length > 1e-9 else None,
                 "footfalls": falls},
        "report": {"gait": "jump" if jumping else ("run" if running else "walk"), "legs_mode": modes,
                   **({"jump": {"run_up_steps": plan.get("run_up_steps", 0), "take_off": plan.get("take_off"),
                                "run_up_speed": round(plan.get("run_up_speed", 0.0) * scale, 5),
                                "jump_distance": round(plan.get("jump_distance", plan["distance"]) * scale, 5),
                                "landing_up": round(sched["jump"]["land_z"] * scale, 5),
                                "apex": round(sched["jump"]["apex"] * scale, 5),
                                "hips_drop_at_top": round(min(drop[i] for i, t_ in enumerate(times) if abs(
                                    t_ - (sched["jump"]["lift"] + sched["jump"]["land"]) / 2.0) <= 0.5 / rate + 1e-9)
                                    * scale, 5) if any(abs(t_ - (sched["jump"]["lift"] + sched["jump"]["land"]) / 2.0)
                                                       <= 0.5 / rate + 1e-9 for t_ in times) else None}}
                    if jumping else {}),
                   "travel_bone": root or pelvis, "ramp_steps": plan.get("ramp", 0),
                   "legs_checked_on": "mesh" if skin is not None else "bones", "legs_skin_checks": skin_checks,
                   "max_flight_seconds": round(max([0.0] + flights), 4),
                   "max_flight_height": round(max([0.0] + [run_cfg["gravity"] * f_ * f_ / 8.0 for f_ in flights]) * scale, 5)
                   if run_cfg else 0.0, "ground": ground, "foot_points": fpts_source, "start_soles_world": start_soles,
                   "max_ground_height": round(max(rises) * scale, 5), "max_slope_deg": round(max(slopes), 2),
                   "max_swing_lift": round(max([sw["clear"] for sw in swing_of.values()], default=0.0) * scale, 5),
                   "forward_world": [round(c, 6) for c in (mw.to_3x3() @ fwd).normalized()], "effectors": effector, "poles": poles,
                   "toe_points": {s: list(v) for s, v in toes.items()}, "foot_roll_deg": round(math.degrees(roll_max), 2),
                   "foot_roll_limit_deg": {s_: round(math.degrees(v_), 2) for s_, v_ in roll_cap.items()},
                   "leg_length": round(leg_len * scale, 5), "max_foot_error": round(max(foot_err, default=0.0), 6),
                   "max_knee_step_deg": round(max((k[0] for k in knee_step), default=0.0), 2),
                   "knee_fast_at": [{"seconds": k[1], "leg": k[2], "deg_per_frame": round(k[0], 1)}
                                    for k in sorted(knee_step, reverse=True)[:5]],
                   "max_pelvis_error": round(max(pelvis_err, default=0.0), 6), "unreachable_keys": impossible,
                   "max_hips_drop": round(max(drop, default=0.0) * scale, 5),
                   "knee_reversed_keys": len(reversed_at), "knee_reversed_at": reversed_at[:10],
                   "knee_sign": knee_sign, "ik_legs_seeded": sorted(seeded), "toes_kept_flat": toe_bones,
                   "swing_bulges": len(bulges),
                   "max_swing_bulge": round(max([max(bulge_at(k_, q / 40) for q in range(1, 40)) for _v, k_ in bulges.values()], default=0.0) * scale, 5),
                   "swing_bulge_peaks": [sorted(round(c_, 3) for _a, c_ in k_) for _v, k_ in bulges.values()],
                   "leg_radius": {s_: [round(r_ * scale, 5) for r_ in leg_r[s_]] + [round(foot_r[s_] * scale, 5)]
                                  for s_ in leg_r},
                   "solve_seconds": round(time.time() - started, 2), "measured_on": "evaluated_pose"},
    }
