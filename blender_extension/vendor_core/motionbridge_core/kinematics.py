"""Forward kinematics on rest geometry (armature space) and the thumb-index contact fit.

Used at calibration time: no scene access, only the :class:`RigData` snapshot and the profile.
"""

from __future__ import annotations

import dataclasses
import hashlib
import itertools
import json
from typing import Any, Iterable, Mapping

from . import mathutil as mu
from .hands import FingerControl, finger_rotations
from .models import RigData
from .profiles import FingerRuntime, OppositionRuntime, ProfileRuntime, runtime

Transform = tuple[mu.Mat3, mu.Vec3]
_OPPOSITION_CACHE: dict[str, dict[str, Any]] = {}


def _rest(rig: RigData, name: str) -> Transform:
    bone = rig.bone(name)
    assert bone is not None
    m = bone.matrix_local
    return mu.mat3_orthonormalize(mu.mat3_from_mat4(m)), (float(m[0][3]), float(m[1][3]), float(m[2][3]))


def _compose(a: Transform, b: Transform) -> Transform:
    return mu.mat3_mul(a[0], b[0]), mu.add(mu.mat3_mul_vec(a[0], b[1]), a[1])


def _inverse(a: Transform) -> Transform:
    rt = mu.mat3_transpose(a[0])
    return rt, mu.scale(mu.mat3_mul_vec(rt, a[1]), -1.0)


class ChainFK:
    """Pose positions of bone tails when only ``rotatable`` bones carry a local rotation."""

    def __init__(self, rig: RigData, rotatable: Iterable[str]) -> None:
        self.rig = rig
        self.rotatable = set(rotatable)
        needed: set[str] = set()
        for name in self.rotatable:
            needed.add(name)
            needed.update(rig.ancestors(name))
        self.rest = {n: _rest(rig, n) for n in needed}
        self.parent = {n: rig.bone(n).parent for n in needed}  # type: ignore[union-attr]
        self.local = {n: _compose(_inverse(self.rest[p]), self.rest[n]) if p is not None else self.rest[n]
                      for n, p in self.parent.items()}
        self.length = {n: rig.bone(n).length for n in needed}  # type: ignore[union-attr]
        self.order = sorted(needed, key=lambda n: (rig.depth(n), n))
        self.affected = {n for n in needed if n in self.rotatable or any(a in self.rotatable for a in rig.ancestors(n))}

    def tails(self, rotations: Mapping[str, mu.Quat], which: Iterable[str]) -> dict[str, mu.Vec3]:
        world: dict[str, Transform] = {}
        for name in self.order:
            if name not in self.affected:
                world[name] = self.rest[name]
                continue
            parent = self.parent[name]
            m = _compose(world[parent], self.local[name]) if parent is not None else self.rest[name]
            q = rotations.get(name)
            if q is not None:
                m = (mu.mat3_mul(m[0], mu.q_to_mat3(q)), m[1])
            world[name] = m
        return {n: mu.add(mu.mat3_mul_vec(world[n][0], (0.0, self.length[n], 0.0)), world[n][1]) for n in which}


def _frange(lo: float, hi: float, steps: int) -> list[float]:
    return [lo + (hi - lo) * i / (steps - 1) for i in range(steps)]


def _pattern_search(objective, start: tuple[float, ...], steps: tuple[float, ...],
                    bounds: tuple[tuple[float, float], ...], rounds: int = 4) -> tuple[tuple[float, ...], float]:
    best, best_cost = start, objective(start)
    step = list(steps)
    for _ in range(rounds):
        improved = True
        while improved:
            improved = False
            for axis, sign in itertools.product(range(len(best)), (-1.0, 1.0)):
                trial = list(best)
                lo, hi = bounds[axis]
                trial[axis] = min(hi, max(lo, trial[axis] + sign * step[axis]))
                cost = objective(tuple(trial))
                if cost < best_cost - 1e-12:
                    best, best_cost, improved = tuple(trial), cost, True
        step = [s / 2.0 for s in step]
    return best, best_cost


def _geometry_key(rig: RigData, fingers: Iterable[FingerRuntime], frame: tuple[mu.Vec3, mu.Vec3, mu.Vec3]) -> str:
    names: set[str] = set()
    joints = []
    for finger in fingers:
        for joint in finger.joints:
            names.add(joint.bone)
            names.update(rig.ancestors(joint.bone))
            joints.append([joint.bone, mu.round_seq(joint.axis, 6), joint.sign, round(joint.lo, 6), round(joint.hi, 6),
                           round(joint.weight, 6), mu.round_seq(joint.reference, 6)])
    bones = [[n, rig.bone(n).parent, [mu.round_seq(row, 6) for row in rig.bone(n).matrix_local]]  # type: ignore[union-attr]
             for n in sorted(names)]
    blob = json.dumps([bones, joints, [mu.round_seq(v, 6) for v in frame]], separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def search_opposition(rig: RigData, frame: tuple[mu.Vec3, mu.Vec3, mu.Vec3], thumb: FingerRuntime,
                      index: FingerRuntime, pinky: FingerRuntime | None) -> dict[str, Any]:
    """Full-opposition rotation of the thumb base bone, chosen by what it lets the hand do.

    Candidates swing the bone toward ``normalize(normal + wa * across + wf * forward)`` (in
    front of the palm, toward the little finger) by ``sigma`` and twist it by ``tau`` about its
    new direction. Each candidate is scored by forward kinematics on the rest geometry: how
    close the thumb tip gets to the little-finger tip at full opposition, plus how close it gets
    to the index tip at partial opposition. Coarse grid, then pattern search; results are cached
    per geometry because calibration runs again whenever a profile is rebuilt."""
    key = _geometry_key(rig, [f for f in (thumb, index, pinky) if f is not None], frame)
    cached = _OPPOSITION_CACHE.get(key)
    if cached is not None:
        return dict(cached)
    forward, across, normal = frame
    meta = rig.bone(thumb.joints[0].bone)
    assert meta is not None
    d = meta.direction
    q_rest = mu.mat3_to_q(mu.mat3_orthonormalize(meta.rest_rotation))
    used = [f for f in (thumb, index, pinky) if f is not None]
    fk = ChainFK(rig, [j.bone for f in used for j in f.joints])
    t_tip, i_tip = thumb.joints[-1].bone, index.joints[-1].bone
    p_tip = pinky.joints[-1].bone if pinky is not None else None
    scale = sum(rig.bone(j.bone).length for j in index.joints) or 1.0  # type: ignore[union-attr]
    thumb_bones = [j.bone for j in thumb.joints]
    index_poses = {c: dict(zip([j.bone for j in index.joints], finger_rotations(index, FingerControl(c))))
                   for c in (0.45, 0.6, 0.75)}
    pinky_poses = ({c: dict(zip([j.bone for j in pinky.joints], finger_rotations(pinky, FingerControl(c))))
                    for c in (0.5, 0.7, 0.9)} if pinky is not None else {})

    def rotation(params: tuple[float, ...]) -> tuple[mu.Quat, float] | None:
        wa, wf, sigma, tau = params
        target = mu.normalize(mu.add(mu.add(normal, mu.scale(across, wa)), mu.scale(forward, wf)))
        axis = mu.cross(d, target)
        if mu.length(axis) < 1e-6:
            return None
        swing = min(sigma, mu.angle_between(d, target))
        s_rot = mu.q_from_axis_angle(mu.normalize(axis), swing)
        q_arm = mu.q_mul(mu.q_from_axis_angle(mu.q_rotate(s_rot, d), tau), s_rot)
        q = mu.q_normalize(mu.q_mul(mu.q_mul(mu.q_conj(q_rest), q_arm), q_rest))
        return (q if q[0] >= 0.0 else (-q[0], -q[1], -q[2], -q[3])), swing

    def reach(q: mu.Quat) -> tuple[float, float]:
        opposed = dataclasses.replace(thumb, opposition=OppositionRuntime(0, q))
        best_p = 0.0
        if p_tip is not None:
            best_p = float("inf")
            for ct in (0.2, 0.45, 0.7):
                base = dict(zip(thumb_bones, finger_rotations(opposed, FingerControl(ct, 0.0, 1.0))))
                for pose in pinky_poses.values():
                    tails = fk.tails({**base, **pose}, (t_tip, p_tip))
                    best_p = min(best_p, mu.length(mu.sub(tails[t_tip], tails[p_tip])))
        best_i = float("inf")
        for o, ct in itertools.product((0.35, 0.7), (0.15, 0.35, 0.55)):
            base = dict(zip(thumb_bones, finger_rotations(opposed, FingerControl(ct, 0.0, o))))
            for pose in index_poses.values():
                tails = fk.tails({**base, **pose}, (t_tip, i_tip))
                best_i = min(best_i, mu.length(mu.sub(tails[t_tip], tails[i_tip])))
        return best_p / scale, best_i / scale

    def objective(params: tuple[float, ...]) -> float:
        rot = rotation(params)
        if rot is None:
            return float("inf")
        p, i = reach(rot[0])
        return p + i

    bounds = ((0.0, 2.0), (0.0, 1.5), (0.3, 1.3), (-2.0, 2.0))
    start = min(itertools.product((0.0, 0.75, 1.5), (0.0, 0.75), (0.7, 1.1), (-1.5, -0.75, 0.0, 0.75)), key=objective)
    best, _cost = _pattern_search(objective, start, (0.375, 0.375, 0.2, 0.375), bounds, rounds=3)
    rot = rotation(best)
    assert rot is not None
    pinky_reach, index_reach = reach(rot[0])
    result = {
        "rotation_local": rot[0],
        "swing_rad": rot[1],
        "twist_rad": best[3],
        "target_weights": [1.0, round(best[0], 4), round(best[1], 4)],
        "pinky_reach": round(pinky_reach, 4) if p_tip is not None else None,
        "index_reach": round(index_reach, 4),
    }
    _OPPOSITION_CACHE[key] = dict(result)
    return result


def fit_thumb_index_contact(rig: RigData, rt: ProfileRuntime, side: str) -> dict[str, Any] | None:
    """Opposition, thumb curl and index curl that bring the thumb tip closest to the index tip.

    Coarse grid, then a pattern search. A mild pull toward index curl 0.55 keeps the pose
    natural when several solutions touch. Returns None without a thumb opposition calibration."""
    thumb, index = rt.finger(side, "thumb"), rt.finger(side, "index")
    if thumb is None or index is None or thumb.opposition is None:
        return None
    thumb_bones = [j.bone for j in thumb.joints]
    index_bones = [j.bone for j in index.joints]
    fk = ChainFK(rig, thumb_bones + index_bones)
    tip_t, tip_i = thumb_bones[-1], index_bones[-1]
    scale = sum(rig.bone(b).length for b in index_bones) or 1.0  # type: ignore[union-attr]

    def measure(o: float, ct: float, ci: float) -> tuple[float, float]:
        rotations = dict(zip(thumb_bones, finger_rotations(thumb, FingerControl(ct, 0.0, o))))
        rotations.update(zip(index_bones, finger_rotations(index, FingerControl(ci))))
        tails = fk.tails(rotations, (tip_t, tip_i))
        d = mu.length(mu.sub(tails[tip_t], tails[tip_i]))
        return d + 0.02 * scale * abs(ci - 0.55), d

    bounds = ((0.2, 1.0), (0.0, 0.9), (0.3, 0.85))
    best_cost, best = float("inf"), (1.0, 0.3, 0.55)
    for point in itertools.product(_frange(*bounds[0], 9), _frange(*bounds[1], 7), _frange(*bounds[2], 6)):
        cost, _d = measure(*point)
        if cost < best_cost:
            best_cost, best = cost, point
    step = 0.1
    while step > 0.004:
        improved = False
        for axis, delta in itertools.product(range(3), (-step, step)):
            trial = list(best)
            trial[axis] = min(bounds[axis][1], max(bounds[axis][0], trial[axis] + delta))
            cost, _d = measure(*trial)
            if cost < best_cost - 1e-12:
                best_cost, best, improved = cost, tuple(trial), True
        if not improved:
            step /= 2.0
    _cost, distance = measure(*best)
    return {
        "opposition": round(best[0], 4),
        "thumb_curl": round(best[1], 4),
        "index_curl": round(best[2], 4),
        "distance": round(distance, 6),
        "relative_distance": round(distance / scale, 4),
    }


def fit_contacts(rig: RigData, profile: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """side -> {"thumb_index": fit} for every side whose thumb has an opposition calibration."""
    rt = runtime(profile)
    out: dict[str, dict[str, Any]] = {}
    for side in profile.get("sides", {}):
        fit = fit_thumb_index_contact(rig, rt, side)
        if fit is not None:
            out[side] = {"thumb_index": fit}
    return out
