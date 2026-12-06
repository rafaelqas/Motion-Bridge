"""move_arm solver (schema 1.10): arm poses from slider-like values, verified on the evaluated scene.

Per key (``motionbridge_core.armpose`` has the meaning of every value):

* **Chest frame.** forward / out / up are the character's axes carried by the chest bone (the bone above the
  clavicle) as it is animated at that time: a hand "in front of the chest" stays there when the torso bends.
* **Wrist.** shoulder + (forward, out, up) x arm length. Farther than the arm reaches (``hand_out_of_reach``) or
  closer than the elbow can fold (``elbow_overfolded``) is refused.
* **Elbow.** A true hinge (``HingeArm``, built from shoulder, elbow and wrist: no flips): the ``elbow`` direction (chest frame) made perpendicular to the
  shoulder-wrist line; one along that line says nothing (``elbow_along_arm``). An upper arm pointing straight back is
  refused (``shoulder_beyond_range``).
* **Hand.** The fingers continue the forearm; the forearm twists so the palm faces ``palm`` as closely as it can,
  then the wrist bends. Between keys the hand's orientation is interpolated relative to the (untwisted) forearm, so
  it turns with the arm the short way, and the twist lives in the forearm, not in the wrist. A twist beyond pronation/supination (``forearm_twisted``) or a palm along the forearm
  (``palm_along_forearm``) is refused. Between keys the hand's orientation (in the chest frame) is slerped.
* **Arcs.** Between keys the wrist travels on an arc about the shoulder (its direction slerped, its distance eased),
  not on a straight line that would pass by the shoulder. The way in and out are keys too: the arm's own animation
  at the start and end of the window, so leaving it and coming back to it follow the same arcs and checks (the layer
  is at full strength over the whole window and equals the animation at its edges).
* Every sample is applied for a moment and measured: the wrist and the elbow where asked, the
  forearm twist, the upper arm and forearm not crossing a part of the body that the arm's own animation does not
  already cross at that frame (``arm_into_body``: the surfaces of the character's own deformed mesh intersect; the
  hand may touch the body, and parts that follow the arm by constraint, like a robot's pistons, are not body) and no
  bone turning more than ``MAX_STEP_DEG`` in one frame (``too_fast``, the same limit as
  validate_animation).
"""

from __future__ import annotations

import math
import os
from typing import Any

import bpy
from mathutils import Matrix, Quaternion, Vector
import numpy as np

from ..vendor_core.motionbridge_core import armpose
from ..vendor_core.motionbridge_core.errors import MBError
from mathutils.bvhtree import BVHTree

from .aim_solver import _deforming_meshes, _dominant_groups
from .look_solver import _basis_q, _set_rotation
from .meshgeom import inside_depth
from .rig_inspector import armature_object
from .walk_solver import _seg_dist

LAYER = "MB_reach"
MAX_FLEX_DEG = 150.0  # the most an elbow folds
MAX_TWIST_DEG = 100.0  # forearm pronation / supination from neutral (thumb up)
MAX_STEP_DEG = 30.0  # per frame, as validate_animation's continuity check
TRACE = False  # diagnosis only: print every sample
BACK_CONE_DEG = 35.0  # an upper arm within this of straight back is beyond the shoulder


def _frame(scene, t: float) -> None:
    f = scene.frame_start + t * scene.render.fps / scene.render.fps_base
    scene.frame_set(int(math.floor(f)), subframe=f - math.floor(f))


def _perp(v: Vector, axis: Vector) -> Vector:
    return v - axis * v.dot(axis)


def _rot3(m: Matrix) -> Matrix:
    return m.to_3x3().normalized()


def _frame_of(a: Vector, n: Vector) -> Matrix:
    """Orthonormal basis (columns) from a direction and a second direction made perpendicular to it."""
    a = a.normalized()
    n = _perp(n, a).normalized()
    return Matrix((a, n, a.cross(n))).transposed()


def _signed_angle(v_from: Vector, v_to: Vector, axis: Vector) -> float:
    a, b = _perp(v_from, axis).normalized(), _perp(v_to, axis).normalized()
    return math.degrees(math.atan2(axis.normalized().dot(a.cross(b)), a.dot(b)))


class HingeArm:
    """The arm as a shoulder ball joint and an elbow hinge, solved from three points: no flips, a true hinge.

    The bones' orientations are built from where the elbow and the wrist go and the hinge axis (across the bend
    plane), keeping each bone's rest relation to its hinge. The hinge convention is read once from the rest pose: its
    bend if it has one, else the front (a straight rest arm folds toward the character's front). The hand bone takes
    the exact target orientation (the wrist absorbs the forearm twist, which the caller has checked)."""

    def __init__(self, bones, chain: list[str], fwd: Vector) -> None:
        self.chain = chain
        up, lo, ha = chain
        r = {n: bones[n].matrix_local for n in chain}
        self.rest = r
        self.rest_rel = {lo: r[up].inverted() @ r[lo], ha: r[lo].inverted() @ r[ha]}
        parent = bones[up].parent
        self.parent = parent.name if parent is not None else None
        self.parent_rel = (bones[parent.name].matrix_local.inverted() @ r[up]) if parent is not None else r[up].copy()
        d_u = (r[lo].translation - r[up].translation).normalized()
        d_l = (r[ha].translation - r[lo].translation).normalized()
        h = d_u.cross(d_l)
        if h.length < math.sin(math.radians(3.0)):
            h = d_u.cross(fwd)  # a straight rest arm: it folds toward the front
        h.normalize()
        self.basis_u = _frame_of(d_u, h).inverted() @ _rot3(r[up])
        self.basis_l = _frame_of(d_l, h).inverted() @ _rot3(r[lo])

    def elbow_of(self, r_u: Matrix, axis: Vector) -> Vector:
        """Where an upper arm with this orientation would bend the elbow (a straight arm still has a hinge)."""
        h = (r_u @ self.basis_u.inverted()).col[1]
        return _perp(axis.cross(h), axis).normalized()

    def forearm_frame(self, shoulder: Vector, elbow: Vector, wrist: Vector, e: Vector) -> Matrix:
        """Where the hand would point with an untwisted forearm and a straight wrist (armature space): the frame in
        which the hand's own orientation is interpolated, so the hand turns with the arm as a real one does."""
        d_l = (wrist - elbow).normalized()
        h = e.cross((wrist - shoulder).normalized())
        return _frame_of(d_l, _perp(h, d_l).normalized()) @ self.basis_l @ _rot3(self.rest_rel[self.chain[2]])

    def canonical(self, shoulder: Vector, elbow: Vector, wrist: Vector, e: Vector,
                  hand_rot: Matrix) -> tuple[Matrix, Matrix]:
        """The upper arm and forearm orientations (armature space) of a true hinge through these points, with the
        forearm turned about its own axis as the hand needs (pronation/supination lives in the forearm, not in the
        wrist: the hand is left with only its bend and side tilt)."""
        d_u = (elbow - shoulder).normalized()
        d_l = (wrist - elbow).normalized()
        axis = (wrist - shoulder).normalized()
        h = e.cross(axis)  # bending moves the elbow toward e: the hinge is e x axis (also for a straight arm)
        r_u = _frame_of(d_u, _perp(h, d_u).normalized()) @ self.basis_u
        r_l = _frame_of(d_l, _perp(h, d_l).normalized()) @ self.basis_l
        rel = _rot3(self.rest_rel[self.chain[2]])
        q = ((r_l @ rel).inverted() @ hand_rot).to_quaternion()  # the hand relative to an untwisted forearm
        if q.w < 0:
            q.negate()
        a = (r_l @ rel).inverted() @ d_l
        tw = 2.0 * math.atan2(Vector((q.x, q.y, q.z)).dot(a), q.w)
        r_l = Quaternion(d_l, tw).to_matrix() @ r_l
        return r_u, r_l

    def twists(self, pose: dict[str, Matrix], shoulder: Vector, elbow: Vector, wrist: Vector, e: Vector,
               hand_rot: Matrix) -> tuple[float, float]:
        """How far the animation's upper arm and forearm are rolled about their own axes from the hinge's
        (radians): kept at the edges of a window so it starts and ends exactly on the animation."""
        up, lo, _ha = self.chain
        out = []
        for r_c, name, d in zip(self.canonical(shoulder, elbow, wrist, e, hand_rot), (up, lo),
                                ((elbow - shoulder).normalized(), (wrist - elbow).normalized())):
            q = (_rot3(pose[name]) @ r_c.inverted()).to_quaternion()
            out.append(2.0 * math.atan2(Vector((q.x, q.y, q.z)).dot(d), q.w))
        return tuple((a + math.pi) % (2 * math.pi) - math.pi for a in out)

    def solve(self, pose: dict[str, Matrix], shoulder: Vector, elbow: Vector, wrist: Vector, e: Vector,
              hand_rot: Matrix, twist: tuple[float, float] = (0.0, 0.0)) -> dict[str, Quaternion]:
        up, lo, ha = self.chain
        r_u, r_l = self.canonical(shoulder, elbow, wrist, e, hand_rot)
        r_u = Quaternion((elbow - shoulder).normalized(), twist[0]).to_matrix() @ r_u
        r_l = Quaternion((wrist - elbow).normalized(), twist[1]).to_matrix() @ r_l
        parent_pose = pose[self.parent] if self.parent else Matrix.Identity(4)
        rest_u = parent_pose @ self.parent_rel
        q_u = (_rot3(rest_u).inverted() @ r_u).to_quaternion()
        pose_u = Matrix.Translation(rest_u.translation) @ r_u.to_4x4()
        rest_l = pose_u @ self.rest_rel[lo]
        q_l = (_rot3(rest_l).inverted() @ r_l).to_quaternion()
        pose_l = Matrix.Translation(rest_l.translation) @ r_l.to_4x4()
        rest_h = pose_l @ self.rest_rel[ha]
        q_h = (_rot3(rest_h).inverted() @ hand_rot).to_quaternion()
        return {up: q_u, lo: q_l, ha: q_h}


ELBOW_TRY = ("out", "back", "down", "forward")  # the elbow directions offered as fixes, most useful first


def _refusal(problems: list[dict[str, Any]]) -> MBError:
    """One refusal with every problem (schema 1.18). The first problem's fields stay at the top level (as before);
    ``problems`` lists them all, each with ``fixes``: changes to the payload that would solve it
    ({"set": {"keys[2].palm": "down"}, "why": ...}), the most useful first."""
    p0 = problems[0]
    msg = p0["message"] + (f" ({len(problems)} problems in all: see details.problems)" if len(problems) > 1 else "")
    details = {k: v for k, v in p0.items() if k != "message"}
    details["problems"] = problems
    return MBError("INVALID_PARAMETER", msg, details)


def _hand_dict(v: Vector) -> dict[str, float]:
    return {"forward": round(v.x, 4), "out": round(v.y, 4), "up": round(v.z, 4)}


def _round_up(x: float, step: float = 0.05) -> float:
    return math.ceil(x / step - 1e-9) * step


def _same_dir(a, b) -> bool:
    va, vb = Vector(a), Vector(b)
    return va.length > 1e-9 and vb.length > 1e-9 and va.normalized().dot(vb.normalized()) > 0.999


def _speed_fixes(seg: int, worst: float, flip: bool, ext: list, keys: list, first_real: int, has_out: bool,
                 times: list) -> list[dict[str, Any]]:
    """What would make a too fast segment readable. A flip (one frame swaps the elbow's side): another elbow at a
    key around it. A quick move: more time, where there is room (a slower way in or out, a key later or earlier,
    or the later keys shifted), scaled by how much too fast it is."""
    ka, kb = seg - first_real, seg - first_real + 1  # the agent's keys around the segment
    elbows: list[dict[str, Any]] = []
    for k_ in (kb, ka):
        if 0 <= k_ < len(keys):
            for n_ in ELBOW_TRY:
                if not _same_dir(armpose.ELBOWS[n_], keys[k_]["elbow"]):
                    elbows.append({"set": {f"keys[{k_}].elbow": n_}, "why": f"elbow '{n_}' at key {k_}"})
    timing = _time_fixes(seg, worst, ext, keys, first_real, has_out, times)
    # opposite directions (straight down to straight up): the arc between them is undefined, no time or elbow helps:
    # a key in between, the arm passing by the side
    between = []
    if 0 <= ka and kb < len(keys) and "hand" in keys[ka] and "hand" in keys[kb]:
        da, db = Vector(keys[ka]["hand"]), Vector(keys[kb]["hand"])
        if da.length > 1e-9 and db.length > 1e-9 and da.normalized().dot(db.normalized()) < math.cos(math.radians(150.0)):
            side_ = _perp(Vector((0.25, 1.0, 0.0)), da.normalized()).normalized() * (0.5 * (da.length + db.length))
            gap = keys[kb]["seconds"] - keys[ka]["seconds"]
            need = max(gap, gap * worst / MAX_STEP_DEG * 0.6, 4.0 / 30.0)
            t_mid = keys[ka]["seconds"] + 0.5 * need
            new = [_payload_key(k_) for k_ in keys]
            shift = need - gap
            for j in range(kb, len(new)):
                new[j]["seconds"] = round(new[j]["seconds"] + shift, 4)
            mid = dict(_payload_key(keys[kb]), seconds=round(t_mid, 4), hand=_hand_dict(side_), elbow="down",
                       palm="neutral")
            new.insert(kb, mid)
            between.append({"set": {"keys": new}, "why": f"a key at {t_mid:.2f} s with the arm out to the side "
                                                        "(the two poses point opposite ways)"})
    # the elbow swapping direction between two neighbouring keys (down then out) rolls the whole arm: the same
    # elbow on both keys is the likeliest fix
    match = []
    if 0 <= ka and kb < len(keys):
        ea, eb = Vector(keys[ka]["elbow"]), Vector(keys[kb]["elbow"])
        if ea.length > 1e-9 and eb.length > 1e-9 and ea.normalized().dot(eb.normalized()) < 0.5:
            name_a = next((n_ for n_, v_ in armpose.ELBOWS.items() if _same_dir(v_, ea)), None)
            name_b = next((n_ for n_, v_ in armpose.ELBOWS.items() if _same_dir(v_, eb)), None)
            if name_a:
                match.append({"set": {f"keys[{kb}].elbow": name_a}, "why": f"the same elbow ('{name_a}') as key {ka}"})
            if name_b:
                match.append({"set": {f"keys[{ka}].elbow": name_b}, "why": f"the same elbow ('{name_b}') as key {kb}"})
    # both kinds, the likelier first: a flip is fixed by the elbow, a quick move by time
    return between + match + ((elbows[:4] + timing) if flip else (timing + elbows[:2]))


def _payload_key(k: dict[str, Any]) -> dict[str, Any]:
    """A checked key back in the payload's form (to send a whole new list of keys as a fix)."""
    out = {"seconds": k["seconds"], "palm": k["palm"], "wrist_bend_deg": k["wrist_bend_deg"],
           "wrist_side_deg": k["wrist_side_deg"], "pass_through": k["pass_through"],
           "elbow": {"forward": k["elbow"][0], "out": k["elbow"][1], "up": k["elbow"][2]}}
    if k.get("held_upright"):
        out["held_upright"] = True
    if "hand" in k:
        out["hand"] = _hand_dict(Vector(k["hand"]))
    elif "palm_on" in k:
        po = k["palm_on"]
        out["palm_on"] = {**({"hand": po["hand"]} if "hand" in po else {"object": po["object"]}), "gap": po["gap"],
                          "offset": {"forward": po["offset"][0], "out": po["offset"][1], "up": po["offset"][2]}}
    else:
        out["point"] = list(k["point"])
    return out


def _time_fixes(seg: int, worst: float, ext: list, keys: list, first_real: int, has_out: bool,
                times: list) -> list[dict[str, Any]]:
    """More time for a too fast segment, where there is room, scaled by how much too fast it is."""
    ka, kb = seg - first_real, seg - first_real + 1
    fixes: list[dict[str, Any]] = []
    f = worst / MAX_STEP_DEG * 1.35  # eased moves peak above their average speed
    if first_real and seg == 0:
        cur = keys[0]["seconds"] - times[0]
        return [{"set": {"in_seconds": round(_round_up(cur * f), 4)}, "why": "a slower way in"}]
    if has_out and seg == len(ext) - 2:
        cur = times[-1] - keys[-1]["seconds"]
        return [{"set": {"out_seconds": round(_round_up(cur * f), 4)}, "why": "a slower way out"}]
    if 0 <= ka and kb < len(keys):
        gap = keys[kb]["seconds"] - keys[ka]["seconds"]
        extra = _round_up(gap * (f - 1.0), 1.0 / 60.0)
        if kb == len(keys) - 1 or keys[kb + 1]["seconds"] - keys[kb]["seconds"] - extra >= 1.0 / 30.0:
            fixes.append({"set": {f"keys[{kb}].seconds": round(keys[kb]["seconds"] + extra, 4)},
                          "why": f"key {kb} {extra:.2f} s later"})
        if ka > 0 and keys[ka]["seconds"] - extra - keys[ka - 1]["seconds"] >= 1.0 / 30.0:
            fixes.append({"set": {f"keys[{ka}].seconds": round(keys[ka]["seconds"] - extra, 4)},
                          "why": f"key {ka} {extra:.2f} s earlier"})
        fixes.append({"set": {f"keys[{j}].seconds": round(keys[j]["seconds"] + extra, 4) for j in range(kb, len(keys))},
                      "why": f"keys {kb} on {extra:.2f} s later"})
    return fixes


def _bone_seg(pose: dict[str, Matrix], bones, name: str) -> tuple[Vector, Vector]:
    m = pose[name]
    return m.translation.copy(), m @ Vector((0.0, bones[name].length, 0.0))


def _bone_radii(arm, meshes, dominant) -> dict[str, float]:
    """How far each bone's skin reaches from it, at rest (the 90th percentile: a capsule that holds its part). The
    arm is only checked against the mesh where these capsules come close (schema 1.18)."""
    from .walk_solver import _seg_dist  # noqa: F401  (the same capsule distance as the legs)
    bones = arm.data.bones
    to_arm = arm.matrix_world.inverted()
    dists: dict[str, list[float]] = {}
    for mo in meshes:
        dom = dominant[mo.name]
        m = to_arm @ mo.matrix_world
        for v, g in zip(mo.data.vertices, dom):
            if g is None or g not in bones:
                continue
            b = bones[g]
            p = m @ v.co
            h, tl = b.head_local, b.tail_local
            ax = tl - h
            u = max(0.0, min(1.0, (p - h).dot(ax) / ax.length_squared)) if ax.length_squared > 1e-12 else 0.0
            dists.setdefault(g, []).append((p - (h + ax * u)).length)
    out = {}
    for g, ds in dists.items():
        ds.sort()
        out[g] = ds[min(len(ds) - 1, int(0.9 * len(ds)))]
    return out


def solve(request: dict[str, Any]) -> dict[str, Any]:
    arm = armature_object(request["character_id"])
    scene = bpy.context.scene
    bones, pbs = arm.data.bones, arm.pose.bones
    mw = arm.matrix_world
    scale = mw.to_scale()[0]
    side = request["side"]
    s = 1.0 if side == "right" else -1.0
    hand = request["hand_bone"]
    lower = bones[hand].parent
    upper = lower.parent if lower is not None else None
    if lower is None or upper is None:
        raise MBError("UNSUPPORTED_RIG", f"{hand!r} needs a forearm and an upper arm above it.",
                      {"bone": hand, "reason": "no_arm_chain"})
    chain = [upper.name, lower.name, hand]
    clav = upper.parent
    chest = (clav.parent or clav) if clav is not None else None
    len_u = (bones[lower.name].head_local - bones[upper.name].head_local).length
    len_l = (bones[hand].head_local - bones[lower.name].head_local).length
    reach = len_u + len_l
    min_d = armpose.min_elbow_distance(len_u, len_l, MAX_FLEX_DEG)
    up0 = (mw.inverted().to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized()
    fwd0 = Vector(request["forward"])
    fwd0 = _perp(fwd0, up0).normalized()
    left0 = up0.cross(fwd0)
    out0 = -left0 if side == "right" else left0
    # the hand at rest: the fingers' direction and the palm normal (armature space)
    bases = [b for b in request.get("finger_bases") or [] if b in bones]
    head0 = bones[hand].head_local
    a0 = (sum((bones[b].head_local for b in bases), Vector()) / len(bases) - head0) if bases else \
        (bones[hand].tail_local - head0)
    n0 = Vector(request["palm_normal"]) if request.get("palm_normal") else Vector((0.0, 0.0, -1.0))
    rest_hand = _rot3(bones[hand].matrix_local)
    rest_basis_inv = _frame_of(a0, n0).inverted()
    keys = request["keys"]
    times = request["times"]
    hold = request.get("after") == "hold"
    subtree = {upper.name} | {b.name for b in upper.children_recursive} | ({clav.name} if clav is not None else set())
    meshes = _deforming_meshes(arm)
    dominant = {m.name: _dominant_groups(m) for m in meshes}
    to_arm = mw.inverted()
    hinge = HingeArm(bones, chain, fwd0)

    def chest_frame() -> tuple[Vector, Vector, Vector, Matrix]:
        """forward, out, up of the chest at the current frame, and the basis (columns)."""
        if chest is None:
            r = Matrix.Identity(3)
        else:
            r = _rot3(pbs[chest.name].matrix) @ _rot3(bones[chest.name].matrix_local).inverted()
        f, o, u = (r @ fwd0).normalized(), (r @ out0).normalized(), (r @ up0).normalized()
        return f, o, u, Matrix((f, o, u)).transposed()

    def elbow_dir(axis: Vector, B: Matrix, hint: Vector, strict: bool = False) -> Vector | None:
        """The elbow direction across the shoulder-wrist line. ``strict``: None when the hint lies along it (a key the
        agent gave). Otherwise continuous: as the hint lines up with the arm, the default direction (down, a little
        out and back), then the back, take over smoothly, the same way everywhere."""
        h = (B @ hint).normalized()
        e = _perp(h, axis)
        if strict:
            return e.normalized() if e.length >= math.sin(math.radians(10.0)) else None
        lim = math.sin(math.radians(25.0))
        for extra in (Vector(armpose.DEFAULT_ELBOW), Vector((-1.0, 0.0, 0.0))):
            k = max(0.0, (lim - e.length) / lim)
            if k <= 0.0:
                break
            e = e + _perp((B @ extra).normalized(), axis) * k
        return e.normalized() if e.length > 1e-9 else axis.orthogonal().normalized()

    palm_vec = {"down": lambda f, o, u: -u, "up": lambda f, o, u: u, "forward": lambda f, o, u: f,
                "back": lambda f, o, u: -f, "in": lambda f, o, u: -o, "out": lambda f, o, u: o}

    # the arm's segments (not the hand: it may touch the body), and what is not body: this arm, its clavicle and
    # the parts that follow the arm by constraint (pistons) with what hangs from them
    hand_set = {hand} | {b.name for b in bones[hand].children_recursive}
    shoulder_set = ({clav.name} | {b.name for b in clav.children_recursive}) if clav is not None else set(subtree)
    # helpers: bones driven by constraints (a robot's pistons), with what hangs from them, never flesh. MotionBridge's
    # own layer (MB_reach on an arm an earlier operation posed) does not make a bone a piston: counted so, the whole
    # arm stopped being checked against the body as soon as it had a layer (fixed in schema 1.18)
    helpers = set()
    for pb in pbs:
        if any(not c.mute and c.influence > 0 and not c.name.startswith("MB_") for c in pb.constraints):
            helpers.add(pb.name)
            helpers.update(b.name for b in bones[pb.name].children_recursive)
    segments = (subtree - hand_set - ({clav.name} if clav is not None else set())) - helpers
    not_body = set(subtree) | shoulder_set
    grown = True
    while grown:  # parts that follow the arm or the shoulder by constraint, and what hangs from them
        grown = False
        for pb in pbs:
            if pb.name in not_body:
                continue
            if any(getattr(c, "target", None) == arm and getattr(c, "subtarget", "") in not_body for c in pb.constraints):
                not_body.add(pb.name)
                not_body.update(b.name for b in bones[pb.name].children_recursive)
                grown = True
    followers = not_body - set(subtree) - shoulder_set
    # what hangs from the clavicle (a robot's shoulder bar, a shoulder pad) is body too, away from the shoulder joint
    # itself: the arm may not cross it on its way past the chest or the head (schema 1.18)
    shoulder_piece = shoulder_set - set(subtree)
    joint_radius = 0.3 * reach

    cross_topo: dict[str, Any] = {}

    def _topo(mo):
        """Which faces of this mesh are the arm's segments, which are body, which are the shoulder's piece (kept only
        away from the joint): read once (the armature deforms the mesh, it does not change its faces)."""
        if mo.name not in cross_topo:
            dom = dominant[mo.name]
            a_f, a_o, b_f, b_o, p_f, p_o = [], [], [], [], [], []
            for poly in mo.data.polygons:
                vs = poly.vertices[:]
                g = dom[vs[0]]
                if g in segments and all(dom[i] in segments for i in vs):
                    a_f.append(vs)
                    a_o.append(g)
                elif g is not None and g not in not_body and all(dom[i] not in not_body for i in vs):
                    b_f.append(vs)
                    b_o.append(g)
                elif g in shoulder_piece and all(dom[i] in shoulder_piece for i in vs):
                    p_f.append(vs)
                    p_o.append(g)

            def packed(faces):
                used = sorted({i for f_ in faces for i in f_})
                remap = {v: j for j, v in enumerate(used)}
                return np.array(used, dtype=np.int64), [[remap[i] for i in f_] for f_ in faces]
            cross_topo[mo.name] = (packed(a_f), a_o, packed(b_f), b_o, p_f, p_o)
        return cross_topo[mo.name]

    def crossings() -> dict[str, set[str]]:
        """Per arm segment bone, the body bones whose surface it intersects at the current pose."""
        dg = bpy.context.evaluated_depsgraph_get()
        joint = np.array(mw @ pbs[upper.name].head, dtype=np.float64)
        joint_r = joint_radius * scale
        av, ap, aowner, bv, bp, bowner = [], [], [], [], [], []

        def add(verts, faces, vlist, flist):
            base = len(vlist)
            vlist.extend(verts)
            flist.extend(faces if base == 0 else [[i + base for i in f_] for f_ in faces])

        for mo in meshes:
            dom = dominant[mo.name]
            ev = mo.evaluated_get(dg)
            me = ev.to_mesh()
            try:
                n = len(me.vertices)
                if n != len(dom) or len(me.polygons) != len(mo.data.polygons):
                    continue
                (a_idx, a_faces), a_o, (b_idx, b_faces), b_o, p_f, p_o = _topo(mo)
                co = np.empty(n * 3, dtype=np.float64)
                me.vertices.foreach_get("co", co)
                m = np.array(ev.matrix_world, dtype=np.float64)
                co = co.reshape(n, 3) @ m[:3, :3].T + m[:3, 3]
                if a_faces:
                    add(co[a_idx].tolist(), a_faces, av, ap)
                    aowner.extend(a_o)
                if b_faces:
                    add(co[b_idx].tolist(), b_faces, bv, bp)
                    bowner.extend(b_o)
                if p_f:  # the shoulder's piece, away from the joint
                    far = np.linalg.norm(co - joint, axis=1) > joint_r
                    keep = [(f_, g) for f_, g in zip(p_f, p_o) if all(far[i] for i in f_)]
                    if keep:
                        used = sorted({i for f_, _g in keep for i in f_})
                        remap = {v: j for j, v in enumerate(used)}
                        add(co[np.array(used, dtype=np.int64)].tolist(), [[remap[i] for i in f_] for f_, _g in keep], bv, bp)
                        bowner.extend(g for _f, g in keep)
            finally:
                ev.to_mesh_clear()
        if not ap or not bp:
            return {}
        out: dict[str, set[str]] = {}
        for ia, ib in BVHTree.FromPolygons(av, ap).overlap(BVHTree.FromPolygons(bv, bp)):
            out.setdefault(aowner[ia], set()).add(bowner[ib])
        return out

    palm_cache: dict[str, Any] = {}

    def palm_face_local(bone: str = hand, normal: Vector = n0) -> tuple[Vector, Vector] | None:
        """The middle of the palm's face and the palm normal, in the hand bone's rest frame (from the skin: the hand's
        vertices on the palm side)."""
        if bone not in palm_cache:
            rinv = bones[bone].matrix_local.inverted()
            n_l = (rinv.to_3x3() @ normal).normalized()
            pts = []
            for mo in meshes:
                m_ = to_arm @ mo.matrix_world
                pts.extend(rinv @ (m_ @ v.co) for v, g in zip(mo.data.vertices, dominant[mo.name]) if g == bone)
            if not pts:
                palm_cache[bone] = None
            else:
                c = sum(pts, Vector()) / len(pts)
                top = max((p - c).dot(n_l) for p in pts)
                face = [p for p in pts if (p - c).dot(n_l) >= 0.5 * top]
                palm_cache[bone] = (sum(face, Vector()) / len(face), n_l)
        return palm_cache[bone]

    # schema 1.23: the other hand (its skin, as animated), for a palm against its palm and for one hand never going
    # through the other
    other = request.get("other_hand") or {}
    o_hand = other.get("hand_bone") if other.get("hand_bone") and other["hand_bone"] in bones else None
    o_set = ({o_hand} | {b.name for b in bones[o_hand].children_recursive}) if o_hand else set()
    o_n0 = Vector(other["palm_normal"]) if other.get("palm_normal") else Vector((0.0, 0.0, -1.0))
    o_topo: dict[str, tuple[Any, list[list[int]]]] = {}  # per mesh: the other hand's vertex indices, its faces
    if o_hand:
        for mo in meshes:
            dom = dominant[mo.name]
            idx = [i for i, g in enumerate(dom) if g in o_set]
            if not idx:
                continue
            remap = {v: j for j, v in enumerate(idx)}
            faces = [[remap[v] for v in p.vertices] for p in mo.data.polygons if all(v in remap for v in p.vertices)]
            if faces:
                o_topo[mo.name] = (np.array(idx, dtype=np.int64), faces)
    o_cache: dict[float, Any] = {}

    def other_hand_surface():
        """The other hand's skin at the current frame (armature space): (BVH, low corner, high corner), or None."""
        t_ = scene.frame_current + scene.frame_subframe
        if t_ in o_cache:
            return o_cache[t_]
        dg = bpy.context.evaluated_depsgraph_get()
        vs, fs = [], []
        for mo in meshes:
            if mo.name not in o_topo:
                continue
            idx, faces = o_topo[mo.name]
            ev = mo.evaluated_get(dg)
            me = ev.to_mesh()
            try:
                n = len(me.vertices)
                if n != len(dominant[mo.name]):
                    continue
                co = np.empty(n * 3, dtype=np.float64)
                me.vertices.foreach_get("co", co)
                m_ = np.array(to_arm @ ev.matrix_world, dtype=np.float64)
                pts = co.reshape(n, 3)[idx] @ m_[:3, :3].T + m_[:3, 3]
                base = len(vs)
                vs.extend(map(Vector, pts.tolist()))
                fs.extend([[base + v for v in f_] for f_ in faces])
            finally:
                ev.to_mesh_clear()
        out = None
        if vs and fs:
            out = (BVHTree.FromPolygons(vs, fs), Vector(tuple(min(c) for c in zip(*vs))),
                   Vector(tuple(max(c) for c in zip(*vs))))
        if len(o_cache) > 64:
            o_cache.clear()
        o_cache[t_] = out
        return out

    def skin_depth(bvh, pts, tol: float, limit: float) -> float:
        """How deep the deepest point is inside the other hand's skin, within ``limit`` of it. The 3-ray vote, not the
        faces' normals: a robot's hand is made of pieces whose normals are not to be trusted, and a ray leaving
        through the cut at the wrist is outvoted by the other two."""
        from .meshgeom import is_inside
        deepest = 0.0
        for p in pts:
            loc, _n, _i, d = bvh.find_nearest(p, limit)
            if loc is None or d <= max(tol, deepest):
                continue
            if is_inside(bvh, p):
                deepest = d
        return deepest

    palm_reports: list[dict[str, Any]] = []
    # schema 1.24: what this hand holds (hold_object) while the keys run: the object turns with the hand, so its
    # tilt is raw data per key and per sample, and held_upright keeps it standing as it stood when picked up
    held_objs: list[dict[str, Any]] = []
    mw3 = mw.to_3x3().normalized()
    world_up = Vector((0.0, 0.0, 1.0))
    try:
        from . import attach as attach_mod
        import json as _json
        for ob_ in attach_mod.attached_objects(request["character_id"]):
            info_ = _json.loads(ob_[attach_mod.PROP])
            if info_.get("bone") != hand:
                continue
            w0_, w1_ = attach_mod.held_window(ob_)
            if w1_ <= times[0] or w0_ > times[-1]:
                continue
            saved_ = scene.frame_current
            attach_mod.set_muted(request["character_id"], True)  # how it stood on its own when picked up
            try:
                _frame(scene, w0_)
                up_local_ = (ob_.matrix_world.to_3x3().normalized().inverted() @ world_up).normalized()
            finally:
                attach_mod.set_muted(request["character_id"], False)
            # well inside the hold (at its first instant the switch to the hand may not have happened yet)
            _frame(scene, w0_ + min(0.1, 0.5 * (w1_ - w0_)))
            rel_ = (mw3 @ _rot3(pbs[hand].matrix)).inverted() @ ob_.matrix_world.to_3x3().normalized()
            scene.frame_set(saved_)
            held_objs.append({"object": ob_.name, "window": (w0_, w1_), "rel": rel_, "up_local": up_local_})
    except Exception as exc_:  # noqa: BLE001 - a broken attachment never blocks the arm: no tilt data then
        if os.environ.get("MB_TRACE_ARM"):
            print("ARMDBG held", exc_)
        held_objs = []

    grips: list[dict[str, Any]] = []  # the palm_on {object} keys, in time: what this hand would carry after each

    def held_at(t_: float) -> dict[str, Any] | None:
        for h_ in held_objs:
            if h_["window"][0] - 1e-6 <= t_ < h_["window"][1]:
                # the hold binds the object to the hand as this arm puts it there at the hold's start (the binding is
                # taken again at commit): the palm_on key on it at or before then says how it sits in the hand
                g_ = [x_ for x_ in grips if x_["object"] == h_["object"] and x_["seconds"] <= h_["window"][0] + 1e-3]
                return dict(h_, rel=g_[-1]["rel"], up_local=g_[-1]["up_local"]) if g_ else h_
        before = [g_ for g_ in grips if g_["seconds"] < t_ - 1e-6]
        return before[-1] if before else None

    def tilt_of(h_: dict[str, Any], r_hand_arm: Matrix) -> tuple[float, Vector]:
        """The held object's tilt (degrees from standing) with the hand at this armature-space rotation."""
        up_w = (mw3 @ r_hand_arm @ h_["rel"]) @ h_["up_local"]
        return math.degrees(up_w.angle(world_up, 0.0)), up_w

    held_reports: list[dict[str, Any]] = []

    def _wrist_bad(r_hand_arm: Matrix, fa: Vector, neutral: Vector) -> bool:
        """True when this hand rotation is beyond the forearm twist or the wrist's range."""
        fr = r_hand_arm @ rest_hand.inverted() @ _frame_of(a0, n0)
        a2, n2 = fr.col[0].normalized(), fr.col[1].normalized()
        n_tw = _perp(fa.rotation_difference(a2).inverted() @ n2, fa).normalized()
        tw2 = s * _signed_angle(neutral, n_tw, fa)
        bend2 = math.degrees(math.atan2(a2.dot(n_tw), a2.dot(fa)))
        side2 = -s * math.degrees(math.asin(max(-1.0, min(1.0, a2.dot(n_tw.cross(fa))))))
        return abs(tw2) > MAX_TWIST_DEG or not -70.0 <= bend2 <= 80.0 or not -35.0 <= side2 <= 20.0

    def stand_up(r_hand_arm: Matrix, up_w: Vector, fa: Vector, neutral: Vector) -> tuple[Matrix, float, float, float, list[str]]:
        """The least turn of the hand about the wrist that stands the held object up: the new hand rotation, the
        forearm twist and wrist bend/side it needs, and what of that is out of range."""
        rw = up_w.rotation_difference(world_up).to_matrix()
        r_new = mw3.inverted() @ rw @ mw3 @ r_hand_arm
        fr = r_new @ rest_hand.inverted() @ _frame_of(a0, n0)
        a2, n2 = fr.col[0].normalized(), fr.col[1].normalized()
        n_un = fa.rotation_difference(a2).inverted() @ n2
        n_tw = _perp(n_un, fa).normalized()
        tw2 = s * _signed_angle(neutral, n_tw, fa)
        bend2 = math.degrees(math.atan2(a2.dot(n_tw), a2.dot(fa)))
        side2 = -s * math.degrees(math.asin(max(-1.0, min(1.0, a2.dot(n_tw.cross(fa))))))
        bad = []
        if abs(tw2) > MAX_TWIST_DEG:
            bad.append(f"{abs(tw2):.0f} degrees of forearm twist (at most {MAX_TWIST_DEG:.0f})")
        if not -70.0 <= bend2 <= 80.0:
            bad.append(f"a wrist bend of {bend2:.0f} degrees (-70..80)")
        if not -35.0 <= side2 <= 20.0:
            bad.append(f"a wrist side of {side2:.0f} degrees (-35..20)")
        return r_new, tw2, bend2, side2, bad
    shape_cache: dict[float, list[Vector]] = {}
    hand_idx: dict[str, Any] = {}

    def k_index(k) -> int:
        return next(i_ for i_, kk in enumerate(keys) if kk is k)

    def hand_shape_local() -> list[Vector]:
        """The hand's skin (the hand and its fingers, as posed at the current frame), in the hand bone's frame."""
        t_ = scene.frame_current + scene.frame_subframe
        if t_ not in shape_cache:
            dg = bpy.context.evaluated_depsgraph_get()
            inv = pbs[hand].matrix.inverted()
            parts = []
            for mo in meshes:
                dom = dominant[mo.name]
                if mo.name not in hand_idx:
                    hand_idx[mo.name] = np.array([i for i, g in enumerate(dom) if g in hand_set], dtype=np.int64)
                idx = hand_idx[mo.name]
                if not len(idx):
                    continue
                ev = mo.evaluated_get(dg)
                me = ev.to_mesh()
                try:
                    n = len(me.vertices)
                    if n != len(dom):
                        continue
                    co = np.empty(n * 3, dtype=np.float64)
                    me.vertices.foreach_get("co", co)
                    m_ = np.array(inv @ to_arm @ ev.matrix_world, dtype=np.float64)
                    parts.append(co.reshape(n, 3)[idx] @ m_[:3, :3].T + m_[:3, 3])
                finally:
                    ev.to_mesh_clear()
            pts = np.concatenate(parts) if parts else np.zeros((0, 3))
            step_ = max(1, len(pts) // 400)
            shape_cache[t_] = [Vector(p) for p in pts[::step_].tolist()]
        return shape_cache[t_]

    def _hand_into_objects(samples, keys, first_real, key_index) -> list[dict[str, Any]]:
        from . import attach as attach_mod

        held = {o.name: attach_mod.held_window(o) for o in attach_mod.attached_objects(request["character_id"])}
        objs = [ob for ob in scene.objects if ob.type == "MESH" and ob not in meshes
                and not ob.hide_get() and not ob.get("motionbridge_owned") and ob.visible_get()]
        if os.environ.get("MB_TRACE_ARM"):
            print("ARMDBG objs", [o.name for o in objs], "held", held, "samples", len(samples))
        if not objs:
            return []
        tol = 0.01 * reach  # a graze while the hand settles onto a contact (6 mm on a 1.7 m body) is not a crossing
        found: dict[int, dict[str, Any]] = {}
        cache: dict[str, tuple[Any, Vector, Vector]] = {}
        for smp in samples:
            if smp["edge"] or smp["seg"] in found:
                continue
            _frame(scene, smp["t"])
            pts = [smp["hand_m"] @ q for q in hand_shape_local()]
            lo_h = Vector(tuple(min(c) for c in zip(*pts)))
            hi_h = Vector(tuple(max(c) for c in zip(*pts)))
            dg = bpy.context.evaluated_depsgraph_get()
            for ob in objs:
                if ob.name in held and held[ob.name][0] - 1e-6 <= smp["t"] < held[ob.name][1]:
                    continue  # in this character's hand then: it moves with it
                ev = ob.evaluated_get(dg)
                key_ = f"{ob.name}:{tuple(round(x, 5) for row in ev.matrix_world for x in row)}"
                if key_ not in cache:
                    me = ev.to_mesh()
                    try:
                        m_ = to_arm @ ev.matrix_world
                        vs = [m_ @ v.co for v in me.vertices]
                        if not vs or not me.polygons:
                            cache[key_] = (None, Vector(), Vector())
                        else:
                            cache[key_] = (BVHTree.FromPolygons(vs, [p.vertices[:] for p in me.polygons]),
                                           Vector(tuple(min(c) for c in zip(*vs))), Vector(tuple(max(c) for c in zip(*vs))))
                    finally:
                        ev.to_mesh_clear()
                bvh, lo_o, hi_o = cache[key_]
                if bvh is None or any(lo_h[i] > hi_o[i] + tol or hi_h[i] < lo_o[i] - tol for i in range(3)):
                    continue
                deepest = inside_depth(bvh, pts, tol)
                if os.environ.get("MB_TRACE_ARM"):
                    print("ARMDBG", ob.name, round(smp["t"], 3), round(deepest * scale, 4), len(pts))
                if deepest > 0.0:
                    found[smp["seg"]] = {
                        "field": "payload.keys", "reason": "hand_into_object",
                        "message": f"The hand would go {deepest * scale:.3g} into {ob.name!r} on its way.",
                        "seconds": round(smp["t"], 4), "object": ob.name, "depth": round(deepest * scale, 5),
                        "between_keys": key_index(smp["seg"]),
                        "action": "add a key that takes the hand around it (above it, or back from it) before it "
                                  "moves on, or move the hand elsewhere", "fixes": []}
                    break
        return [found[k_] for k_ in sorted(found)]

    def _hand_into_hand(samples, key_index) -> list[dict[str, Any]]:
        if not o_topo:
            return []
        tol = 0.01 * reach  # the same graze as against objects
        oside = other.get("side", "other")
        found: dict[int, dict[str, Any]] = {}
        for smp in samples:
            if smp["edge"] or smp["seg"] in found:
                continue
            if (smp["pose"][o_hand].translation - smp["pts"][2]).length > 0.75 * reach:
                continue  # the wrists too far apart for the hands to touch
            _frame(scene, smp["t"])
            got = other_hand_surface()
            if got is None:
                continue
            bvh, lo_o, hi_o = got
            pts = [smp["hand_m"] @ q for q in hand_shape_local()]
            lo_h = Vector(tuple(min(c) for c in zip(*pts)))
            hi_h = Vector(tuple(max(c) for c in zip(*pts)))
            if any(lo_h[i] > hi_o[i] + tol or hi_h[i] < lo_o[i] - tol for i in range(3)):
                continue
            deepest = skin_depth(bvh, pts, tol, 0.08 * reach)
            if deepest > 0.0:
                found[smp["seg"]] = {
                    "field": "payload.keys", "reason": "hand_into_hand",
                    "message": f"This hand would go {deepest * scale:.3g} into the {oside} hand.",
                    "seconds": round(smp["t"], 4), "depth": round(deepest * scale, 5),
                    "between_keys": key_index(smp["seg"]),
                    "action": f"meet it with a key palm_on {{hand: '{oside}'}} at that time, or keep this hand "
                              "farther from it there", "fixes": []}
        return [found[k_] for k_ in sorted(found)]

    def _palm_on_offset(k, f, o, u, B, sh, key_pose):
        """schema 1.20: the wrist offset (chest frame, arm lengths) that puts the palm's face ``gap`` from the object,
        on the side the palm faces, aimed at the object's middle (plus ``offset``). The palm's direction is the key's
        own (palm, wrist bends): the palm is put where it then faces the object. None: no side faces it; a dict: a
        problem."""
        po = k["palm_on"]
        pf = palm_face_local()
        if pf is None:
            return {"reason": "no_palm_vertices", "message": "No palm vertices (weighted to the hand bone).",
                    "action": "use hand or point", "fixes": []}
        p_loc, n_loc = pf
        if "hand" in po:  # schema 1.23: the other hand's palm, as animated at this time
            got = other_hand_surface() if o_hand else None
            o_pf = palm_face_local(o_hand, o_n0) if o_hand else None
            if got is None or o_pf is None:
                return {"reason": "other_hand_not_mapped", "message": f"The {po['hand']} hand's skin is not known.",
                        "action": "calibrate that hand, or use hand / point", "fixes": []}
            bvh, lo_, hi_ = got
            o_m = pbs[o_hand].matrix
            centre = o_m @ o_pf[0] + B @ Vector(po["offset"]) * reach
            o_normal = (o_m.to_3x3() @ o_pf[1]).normalized()

            def depth_of(pts, tol):
                return skin_depth(bvh, pts, tol, 0.08 * reach)
        else:
            obj = bpy.data.objects.get(po["object"])
            if obj is None or obj.type != "MESH":
                return {"reason": "object_not_found", "message": f"No mesh object named {po['object']!r}.",
                        "action": "name a mesh object of the scene", "fixes": []}
            dg = bpy.context.evaluated_depsgraph_get()
            ev = obj.evaluated_get(dg)
            me = ev.to_mesh()
            try:
                m_ = to_arm @ ev.matrix_world
                verts = [m_ @ v.co for v in me.vertices]
                bvh = BVHTree.FromPolygons(verts, [p.vertices[:] for p in me.polygons])
            finally:
                ev.to_mesh_clear()
            if not verts:
                return None
            lo_ = Vector(tuple(min(c) for c in zip(*verts)))
            hi_ = Vector(tuple(max(c) for c in zip(*verts)))
            centre = (lo_ + hi_) / 2 + B @ Vector(po["offset"]) * reach
            o_normal = None

            def depth_of(pts, tol):
                return inside_depth(bvh, pts, tol)
        big = (hi_ - lo_).length + reach
        gap = po["gap"] * reach + 0.0015 * reach  # a hair off the surface: touching, never inside
        wrist = centre - (centre - sh).normalized() * (0.15 * reach)
        off = B.inverted() @ ((wrist - sh) / reach)
        if off.length > 0.98:
            off = off.normalized() * 0.98
        for _it in range(12):
            scratch: list = []
            res = key_pose(off, False, refuse=lambda *a, **kw: scratch.append(a), n_before=len(problems))
            if res is None:
                return off  # the real call refuses it, with the reason
            _q, r_h, wrist_now = res
            d = (r_h @ n_loc).normalized()
            hit = bvh.ray_cast(centre - d * big, d, 2 * big)
            if hit[0] is None:
                return None
            delta = (hit[0] - d * gap) - (wrist_now + r_h @ p_loc)
            off = B.inverted() @ ((wrist_now + delta - sh) / reach)
            if delta.length < 1e-4 * reach:
                break
        # the whole hand, as posed at this time, must stay out of the object: a palm cannot lie flat on a curved
        # surface (the thumb's root sinks into a cup). Back the hand off along the palm normal until nothing is in.
        local = hand_shape_local()
        pushed = 0.0
        base = None  # where the backing off started: (wrist, direction)

        def depth_at(off_):
            res_ = key_pose(off_, False, refuse=lambda *a, **kw: None, n_before=len(problems))
            if res_ is None:
                return None, None
            return depth_of([res_[2] + res_[1] @ q for q in local], 1e-4 * reach), res_

        for _it in range(8):
            depth, res = depth_at(off)
            if res is None:
                break
            _q, r_h, wrist_now = res
            d = (r_h @ n_loc).normalized()
            if depth <= 0.0:
                break
            if base is None:
                base = (wrist_now.copy(), d.copy())
            step = depth + 0.0015 * reach
            pushed += step
            off = B.inverted() @ ((wrist_now - d * step - sh) / reach)
        if base is not None and pushed > 0.0:
            # the steps overshoot (a tilted palm: its corner goes in first): the least backing off with nothing in
            w0, d0 = base
            lo_s, hi_s = 0.0, pushed
            if (depth_at(B.inverted() @ ((w0 - d0 * hi_s - sh) / reach))[0] or 0.0) <= 0.0:
                for _it in range(8):
                    mid = 0.5 * (lo_s + hi_s)
                    dm, _r = depth_at(B.inverted() @ ((w0 - d0 * mid - sh) / reach))
                    if dm is not None and dm <= 0.0:
                        hi_s = mid
                    else:
                        lo_s = mid
                hi_s = min(pushed, hi_s + 0.001 * reach)  # a hair off the surface
                off = B.inverted() @ ((w0 - d0 * hi_s - sh) / reach)
                pushed = hi_s
        rep_ = {"key": k_index(k), **({"hand": po["hand"]} if "hand" in po else {"object": po["object"]}),
                "backed_off": round(pushed * scale, 5),
                "palm_gap": round((po["gap"] * reach + 0.0015 * reach + pushed) * scale, 5)}
        if o_normal is not None:  # raw: how squarely the palms face each other (0: flat against each other)
            res = key_pose(off, False, refuse=lambda *a, **kw: None, n_before=len(problems))
            if res is not None:
                d_now = (res[1] @ n_loc).normalized()
                rep_["palms_angle_deg"] = round(math.degrees(d_now.angle(-o_normal)), 1)
        palm_reports.append(rep_)
        return off

    muted = []
    for b in chain:
        con = pbs[b].constraints.get(LAYER)
        if con is not None and not con.mute:
            con.mute = True
            muted.append(con)
    # schema 1.24: the objects this character holds are read where they are on their own (a cup the hand will pick
    # up stands on the table at the palm_on key, whatever this arm did before), as grasp_object reads them
    from . import attach as _attach_mod
    _attach_mod.set_muted(request["character_id"], True)
    saved = scene.frame_current
    deltas, wrist_err, elbow_err, twists, checked = [], [], [], [], []
    max_step = {"deg": 0.0, "at": None}
    problems: list[dict[str, Any]] = []  # schema 1.18: every problem at once, each with the fixes that would pass
    try:
        # 1. per key: the wrist offset (a point becomes an offset at its time) and the hand in the chest frame
        offsets, key_orient = [], []
        for i, k in enumerate(keys):
            field = f"payload.keys[{i}]"
            n_before = len(problems)

            def refuse(reason: str, message: str, action: str, fixes: list | None = None, **extra: Any) -> None:
                problems.append(dict({"field": field, "reason": reason, "key": i, "seconds": k["seconds"],
                                      "message": message, "action": action, "fixes": fixes or []}, **extra))

            _frame(scene, k["seconds"])
            f, o, u, B = chest_frame()
            sh = pbs[upper.name].head.copy()

            def key_pose(off: Vector, by_hand: bool, refuse=refuse, k=k, i=i, f=f, o=o, u=u, B=B, sh=sh,
                         n_before=n_before):
                """The hand at this key with the wrist at ``off``: (forearm-relative orientation, hand rotation in
                armature space, wrist), or None after refusing."""
                d = off.length * reach
                if d > reach * 1.0005:
                    h_ = off.normalized() * 0.99
                    refuse("hand_out_of_reach", "The wrist would be farther than the arm reaches.",
                           "bring the hand closer (|hand| <= 1 arm length)",
                           [{"set": {f"keys[{i}].hand": _hand_dict(h_)}, "why": "the same direction, within reach"}]
                           if by_hand else [], distance=round(off.length, 4))
                    return None
                if d < min_d * 0.999:
                    h_ = off.normalized() * (min_d / reach * 1.03) if off.length > 1e-9 else Vector((min_d / reach * 1.03, 0, 0))
                    refuse("elbow_overfolded", "The wrist would be closer to the shoulder than the elbow can fold.",
                           "move the hand farther from the shoulder",
                           [{"set": {f"keys[{i}].hand": _hand_dict(h_)}, "why": "the same direction, as close as the elbow folds"}]
                           if by_hand else [], distance=round(off.length, 4), min_distance=round(min_d / reach, 4))
                    return None
                wrist = sh + B @ off * reach
                axis = (wrist - sh).normalized()
                e = elbow_dir(axis, B, Vector(k["elbow"]), strict=True)
                if e is None:
                    alts = [n_ for n_ in ELBOW_TRY if elbow_dir(axis, B, Vector(armpose.ELBOWS[n_]), strict=True) is not None]
                    refuse("elbow_along_arm", "The elbow direction lies along the arm: it does not say where the elbow goes.",
                           "point the elbow across the arm (for a raised arm: out or back)",
                           [{"set": {f"keys[{i}].elbow": n_}, "why": f"elbow '{n_}' is across the arm"} for n_ in alts[:3]])
                    return None
                dist = min(d, 0.999 * reach)
                cos_a = (len_u ** 2 + dist ** 2 - len_l ** 2) / (2 * len_u * dist)
                ang = math.acos(max(-1.0, min(1.0, cos_a)))
                elbow = sh + axis * (len_u * math.cos(ang)) + e * (len_u * math.sin(ang))
                up_dir = (elbow - sh).normalized()
                if up_dir.dot(-f) > math.cos(math.radians(BACK_CONE_DEG)):
                    h_ = (off.normalized() + Vector((0.6, 0.0, 0.0))).normalized() * off.length
                    refuse("shoulder_beyond_range", "The upper arm would point straight back, beyond the shoulder.",
                           "bring the hand more forward or change elbow_deg",
                           [{"set": {f"keys[{i}].hand": _hand_dict(h_)}, "why": "the hand more forward"}] if by_hand else [])
                    return None
                fa = (wrist - elbow).normalized()
                neutral = s * axis.cross(e)
                if neutral.length < 1e-6:
                    neutral = s * fa.cross(e)

                def palm_twist(palm: str) -> float | None:
                    """The forearm twist this palm needs at this key (None: the palm faces along the forearm)."""
                    w_ = neutral if palm == "neutral" else palm_vec[palm](f, o, u)
                    if _perp(w_, fa).length < math.sin(math.radians(15.0)):
                        return None
                    return s * _signed_angle(neutral, _perp(w_, fa).normalized(), fa)

                def palm_fixes() -> list[dict[str, Any]]:
                    ok = sorted((abs(tw_), p_) for p_ in armpose.PALMS if p_ != k["palm"]
                                for tw_ in [palm_twist(p_)] if tw_ is not None and abs(tw_) <= MAX_TWIST_DEG)
                    return [{"set": {f"keys[{i}].palm": p_}, "why": f"palm '{p_}' needs {tw_:.0f} degrees of forearm twist"}
                            for tw_, p_ in ok[:3]]

                want = neutral if k["palm"] == "neutral" else palm_vec[k["palm"]](f, o, u)
                if _perp(want, fa).length < math.sin(math.radians(15.0)):
                    refuse("palm_along_forearm", "The palm would face along the forearm: no forearm twist does that.",
                           "use another palm, or bend the wrist (wrist_bend_deg)", palm_fixes())
                    return None
                n = _perp(want, fa).normalized()
                twist = s * _signed_angle(neutral, n, fa)
                if abs(twist) > MAX_TWIST_DEG:
                    refuse("forearm_twisted", f"That palm needs {abs(twist):.0f} degrees of forearm twist "
                           f"(at most {MAX_TWIST_DEG:.0f} from thumb-up).", "change palm or elbow_deg", palm_fixes(),
                           twist_deg=round(twist, 1), max_twist_deg=MAX_TWIST_DEG)
                    return None
                if len(problems) > n_before:
                    return None
                a = fa.copy()
                bend, side_ = k["wrist_bend_deg"], k["wrist_side_deg"]
                if abs(bend) > 1e-9:
                    q = Quaternion(a.cross(n), math.radians(bend))
                    a, n = q @ a, q @ n
                if abs(side_) > 1e-9:
                    q = Quaternion(n, math.radians(-s * side_))
                    a = q @ a
                r_hand = _frame_of(a, n) @ rest_basis_inv @ rest_hand  # armature space
                h_ = held_at(k["seconds"])
                if h_ is not None:
                    tilt_, up_w = tilt_of(h_, r_hand)
                    rep_h = {"key": i, "object": h_["object"], "tilt_deg": round(tilt_, 1),
                             **({"held_from_key": h_["from_key"]} if "from_key" in h_ else {})}
                    if k.get("held_upright") and tilt_ > 0.5:
                        r_new, tw2, bend2, side2, bad = stand_up(r_hand, up_w, fa, neutral)
                        if bad:
                            if k.get("_probe"):
                                return None
                            # verified fixes: another palm or elbow with which the object does stand up here
                            fx = []
                            for what, val in [("palm", p_) for p_ in armpose.PALMS if p_ != k["palm"]] + \
                                    [("elbow", e_) for e_ in ELBOW_TRY if armpose.ELBOWS[e_] != tuple(k["elbow"])]:
                                kt = dict(k, _probe=True, **{what: armpose.ELBOWS[val] if what == "elbow" else val})
                                if key_pose(off, by_hand, refuse=lambda *a_, **kw_: None, k=kt,
                                            n_before=len(problems)) is not None:
                                    fx.append({"set": {f"keys[{i}].{what}": val},
                                               "why": f"{what} '{val}' lets the wrist stand it up"})
                                if len(fx) >= 3:
                                    break
                            if by_hand and len(fx) < 3:  # the hand lower or more forward: the forearm less steep
                                for dv in [Vector((0.0, 0.0, -0.08 * j_)) for j_ in (1, 2, 3, 4)] + \
                                        [Vector((0.08 * j_, 0.0, -0.08 * j_)) for j_ in (1, 2, 3)]:
                                    off2 = off + dv
                                    if off2.length > 0.98:
                                        off2 = off2.normalized() * 0.98
                                    if key_pose(off2, by_hand, refuse=lambda *a_, **kw_: None, k=dict(k, _probe=True),
                                                n_before=len(problems)) is not None:
                                        fx.append({"set": {f"keys[{i}].hand": _hand_dict(off2)},
                                                   "why": "the hand there lets the wrist stand it up"})
                                        break
                            refuse("held_not_upright", f"Standing {h_['object']!r} up at this key needs "
                                   + " and ".join(bad) + f"; it would stay {tilt_:.0f} degrees tilted.",
                                   "another palm (the palm facing in or down turns the wrist less), the hand lower or "
                                   "farther out, or drop held_upright and accept the tilt",
                                   fx + [{"set": {f"keys[{i}].held_upright": False},
                                          "why": f"the object tilts {tilt_:.0f} degrees here"}],
                                   object=h_["object"], tilt_deg=round(tilt_, 1), twist_deg=round(tw2, 1),
                                   wrist_bend_deg=round(bend2, 1), wrist_side_deg=round(side2, 1))
                            return None
                        r_hand = r_new
                        rep_h.update(tilt_deg=round(tilt_of(h_, r_hand)[0], 1), upright=True,
                                     wrist={"twist_deg": round(tw2, 1), "bend_deg": round(bend2, 1),
                                            "side_deg": round(side2, 1)})
                    if k.get("_probe") or ("from_key" in h_ and not k.get("held_upright")):
                        pass
                    elif not any(x_["key"] == i for x_ in held_reports):
                        held_reports.append(rep_h)
                    else:
                        held_reports[:] = [rep_h if x_["key"] == i else x_ for x_ in held_reports]
                return (hinge.forearm_frame(sh, elbow, sh + axis * dist, e).inverted() @ r_hand).to_quaternion(), r_hand, wrist

            if "palm_on" in k:  # schema 1.20: find the wrist that puts the palm's face against the object
                off = _palm_on_offset(k, f, o, u, B, sh, key_pose)
                if off is None:
                    what = (f"the {k['palm_on']['hand']} hand" if "hand" in k["palm_on"]
                            else repr(k["palm_on"]["object"]))
                    refuse("palm_on_misses", f"No side of {what} faces this palm from there.",
                           "another palm direction, or an offset that aims at it")
                    continue
                if isinstance(off, dict):
                    problems.append(dict(off, field=field, key=i, seconds=k["seconds"]))
                    continue
            elif "point" in k:
                rel = (to_arm @ Vector(k["point"]) - sh) / reach
                off = Vector((rel.dot(f), rel.dot(o), rel.dot(u)))
            else:
                off = Vector(k["hand"])
            res = key_pose(off, "hand" in k)
            if res is None:
                continue
            if "palm_on" in k and "object" in k["palm_on"] and k["palm_on"]["object"] in bpy.data.objects:
                ob_g = bpy.data.objects[k["palm_on"]["object"]]  # as it stands at this key (the scene is at it)
                rot_g = ob_g.matrix_world.to_3x3().normalized()
                grips.append(dict(object=ob_g.name, seconds=k["seconds"], from_key=i,
                                  rel=(mw3 @ res[1]).inverted() @ rot_g,
                                  up_local=(rot_g.inverted() @ world_up).normalized()))
            offsets.append(off)
            key_orient.append(res[0])
        if problems:  # every key's problem at once (nothing heavy was computed yet)
            raise _refusal(problems)
        # 2. the way in and out are keys too: the arm's own animation where the window starts and ends (so the arm
        #    leaves it and comes back to it along the same arcs, checked like the rest)
        def anim_key(t: float) -> dict[str, Any]:
            _frame(scene, t)
            _f, _o, _u, B = chest_frame()
            sh, el, wr = (pbs[b].head.copy() for b in chain)
            axis = (wr - sh).normalized()
            e = _perp(el - sh, axis)
            # an arm nearly straight in the animation: its elbow goes where the upper arm's own hinge says
            if e.length < math.sin(math.radians(10.0)) * len_u:
                e = hinge.elbow_of(_rot3(pbs[upper.name].matrix), axis)
            e.normalize()
            return {"seconds": t, "pass_through": False, "off": B.inverted() @ ((wr - sh) / reach),
                    "elbow": tuple(B.inverted() @ e), "e_arm": e,
                    "orient": (hinge.forearm_frame(sh, el, wr, e).inverted() @ _rot3(pbs[hand].matrix)).to_quaternion(),
                    "pts": (sh, el, wr), "B": B,
                    "pose": {b: pbs[b].matrix.copy() for b in chain}}

        ext = []
        if keys[0]["seconds"] - times[0] > 1e-6:
            ext.append(anim_key(times[0]))
        for k, off, q in zip(keys, offsets, key_orient):
            ext.append({"seconds": k["seconds"], "pass_through": k["pass_through"], "off": off,
                        "elbow": k["elbow"], "orient": q, "upright": bool(k.get("held_upright")),
                        "grip": "palm_on" in k and "object" in k["palm_on"]})
        if not hold and times[-1] - keys[-1]["seconds"] > 1e-6:
            ext.append(anim_key(times[-1]))
        for x in ext:  # the roll of each bone about its own axis: the animation's at the edges, the hinge's at keys
            if "pts" in x:
                sh_, el_, wr_ = x["pts"]
                axis_ = (wr_ - sh_).normalized()
                e_ = x["e_arm"]
                x["tw"] = hinge.twists(x["pose"], sh_, el_, wr_, e_, _rot3(x["pose"][hand]))
            else:
                x["tw"] = (0.0, 0.0)
        for a_, b_ in zip(ext, ext[1:]):  # the short way between orientations
            if a_["orient"].dot(b_["orient"]) < 0:
                b_["orient"] = -b_["orient"]
        chans = {"d": [x["off"].length for x in ext], "ef": [x["elbow"][0] for x in ext],
                 "eo": [x["elbow"][1] for x in ext], "eu": [x["elbow"][2] for x in ext],
                 "tu": [x["tw"][0] for x in ext], "tl": [x["tw"][1] for x in ext]}
        dirs = [x["off"].normalized() for x in ext]
        first_real = 1 if keys[0]["seconds"] - times[0] > 1e-6 else 0  # ext[0] is the way in
        has_out = not hold and ext[-1]["seconds"] > keys[-1]["seconds"] + 1e-9

        def key_index(seg: int) -> list[int]:
            """The agent's keys around a segment of ext (for the refusal messages)."""
            return [max(0, min(len(keys) - 1, seg - first_real)), max(0, min(len(keys) - 1, seg + 1 - first_real))]

        rate = scene.render.fps / scene.render.fps_base

        def world_q() -> dict[str, Quaternion]:
            """Each arm bone's rotation relative to its parent: what the arm itself does (a torso that jumps in the
            animation carries the arm, and that jump is not this arm's), as validate_animation measures."""
            out = {}
            for b in chain:
                par = pbs[b].parent
                m = pbs[b].matrix if par is None else par.matrix.inverted() @ pbs[b].matrix
                out[b] = _rot3(m).to_quaternion()
            return out

        seg_steps: dict[int, list[tuple[float, float, str]]] = {}  # per segment: (step per frame, seconds, bone)

        def note_step(qs, prev, dt_frames, t, seg):
            worst = (0.0, None)
            for b in chain:
                step = math.degrees(qs[b].rotation_difference(prev[b]).angle)
                step = min(step, 360.0 - step) / max(dt_frames, 1e-9)
                if step > worst[0]:
                    worst = (step, b)
                if step > max_step["deg"]:
                    max_step.update(deg=step, at=(round(t, 4), b))
            seg_steps.setdefault(seg, []).append((worst[0], round(t, 4), worst[1]))

        # without a way in, the first key must not jump from the frame before it as animated (with one, the window's
        # first sample is the animation itself, and the animation's own jumps are not this arm's)
        prev_q, prev_t = None, None
        if first_real == 0:
            _frame(scene, times[0] - 1.0 / rate)
            prev_q, prev_t = world_q(), times[0] - 1.0 / rate
        # 3a. per sample: the wrist along an arc about the shoulder (direction slerped, distance eased), the elbow and
        #     the hand interpolated, solved, applied and measured (no mesh yet: the light checks first)
        samples = []
        held_max: dict[str, tuple[float, float]] = {}
        for t in times:
            _frame(scene, t)
            pose = {pb.name: pb.matrix.copy() for pb in pbs}
            _f, _o, _u, B = chest_frame()
            seg, ou = armpose.orientation_u(ext, t)
            c = armpose.interpolate(ext, chans, t)
            if ou <= 0.0:
                direction = dirs[seg]
            else:
                direction = Quaternion().slerp(dirs[seg].rotation_difference(dirs[seg + 1]), ou) @ dirs[seg]
            sh = pose[upper.name].translation
            off = direction * min(c["d"], 0.999)
            wrist = sh + B @ off * reach
            axis = (wrist - sh).normalized()
            e = elbow_dir(axis, B, Vector((c["ef"], c["eo"], c["eu"])))
            dist = min((wrist - sh).length, 0.999 * reach)
            cos_a = (len_u ** 2 + dist ** 2 - len_l ** 2) / (2 * len_u * dist)
            ang = math.acos(max(-1.0, min(1.0, cos_a)))
            elbow_pt = sh + axis * (len_u * math.cos(ang)) + e * (len_u * math.sin(ang))
            qk = ext[seg]["orient"] if ou <= 0.0 else ext[seg]["orient"].slerp(ext[seg + 1]["orient"], ou)
            r_hand = hinge.forearm_frame(sh, elbow_pt, sh + axis * dist, e) @ qk.to_matrix()
            h_ = held_at(t)
            nxt = ext[seg + 1] if seg + 1 < len(ext) else ext[seg]
            stands = [x_.get("upright") or x_.get("grip") for x_ in (ext[seg], nxt)]
            asked = ext[seg].get("upright") or nxt.get("upright")
            if h_ is not None and "from_key" in h_ and not asked:
                h_ = None  # planned before hold_object: the grip only counts where the agent asked to stand it up
            if h_ is not None and asked and all(stands) and ou > 0.0:
                fa_s = ((sh + axis * dist) - elbow_pt).normalized()
                neutral_s = s * axis.cross(e)
                tl_, up_s = tilt_of(h_, r_hand)
                if tl_ > 0.5:
                    r_try, _tw, _bd, _sd, bad_s = stand_up(r_hand, up_s, fa_s, neutral_s)
                    if not bad_s:
                        r_hand = r_try
                    else:  # as far as the wrist goes
                        lo_f, hi_f = 0.0, 1.0
                        q0_, q1_ = r_hand.to_quaternion(), r_try.to_quaternion()
                        for _it in range(8):
                            mid_f = 0.5 * (lo_f + hi_f)
                            r_mid = q0_.slerp(q1_, mid_f).to_matrix()
                            if _wrist_bad(r_mid, fa_s, neutral_s):
                                hi_f = mid_f
                            else:
                                lo_f = mid_f
                        r_hand = q0_.slerp(q1_, lo_f).to_matrix()
            solved = hinge.solve(pose, sh, elbow_pt, sh + axis * dist, e, r_hand, (c["tu"], c["tl"]))
            d = {b: list(_basis_q(pbs[b]).inverted() @ solved[b]) for b in chain}
            edge = (t == times[0] and first_real == 1) or (t == times[-1] and not hold and ext[-1]["seconds"] == t
                                                             and t > keys[-1]["seconds"])
            if edge:  # the window's edges are the animation itself: exactly no change (no solver round-off)
                d = {b: [1.0, 0.0, 0.0, 0.0] for b in chain}
            deltas.append(d)
            if h_ is not None and not edge:
                tl_ = tilt_of(h_, r_hand)[0]
                cur = held_max.get(h_["object"])
                if cur is None or tl_ > cur[0]:
                    held_max[h_["object"]] = (tl_, t)
            samples.append({"t": t, "d": d, "edge": edge, "seg": seg, "pose": pose,
                            "pts": (sh.copy(), elbow_pt.copy(), (sh + axis * dist).copy()),
                            "hand_m": Matrix.Translation(sh + axis * dist) @ r_hand.to_4x4()})
            between = keys[0]["seconds"] - 1e-6 <= t <= keys[-1]["seconds"] + 1e-6
            kept = {b: pbs[b].matrix_basis.copy() for b in chain}
            try:
                for b in chain:
                    _set_rotation(pbs[b], _basis_q(pbs[b]) @ Quaternion(d[b]))
                bpy.context.view_layer.update()
                hu, hl, hh = (pbs[b] for b in chain)
                if not edge:
                    wrist_err.append((hh.head - wrist).length * scale)
                    got = _perp(hl.head - hu.head, axis)
                    if got.length > math.sin(math.radians(10.0)) * len_u:  # a straight arm has no elbow direction
                        elbow_err.append(math.degrees(got.angle(e)))
                if between:  # the forearm twist of the agent's poses (the animation's own is not ours to judge)
                    fa = (hh.head - hl.head).normalized()
                    palm_now = _rot3(hh.matrix) @ rest_hand.inverted() @ _frame_of(a0, n0).col[1]
                    twists.append(s * _signed_angle(s * axis.cross(e), palm_now, fa))
                qs = world_q()
                if prev_q is not None and t > prev_t:
                    # the turn between two samples belongs to the segment between them (one ending on a key is the
                    # move arriving at that key, not the next one)
                    seg_mid, _u = armpose.orientation_u(ext, 0.5 * (t + prev_t))
                    note_step(qs, prev_q, (t - prev_t) * rate, t, seg_mid)
                if TRACE:
                    print("ARMDBG", round(t, 4), "tw", round(math.degrees(c["tu"]), 1), round(math.degrees(c["tl"]), 1),
                          "e", [round(x_, 2) for x_ in e], "seg", seg, round(ou, 3))
                prev_q, prev_t = qs, t
            finally:
                for b, m in kept.items():
                    pbs[b].matrix_basis = m
                bpy.context.view_layer.update()
        if not hold and ext[-1]["seconds"] <= keys[-1]["seconds"]:  # no way out: the frame after must not jump
            _frame(scene, times[-1] + 1.0 / rate)
            note_step(world_q(), prev_q, 1.0, times[-1] + 1.0 / rate, len(ext) - 1)
        # every segment that turns too fast, with what would fix it: more time when the turn is just quick, another
        # elbow direction when one frame flips (a flip does not get slower with more time)
        for seg in sorted(seg_steps):
            steps = seg_steps[seg]
            worst, t_at, bone = max(steps)
            if worst <= MAX_STEP_DEG:
                continue
            typical = sorted(x[0] for x in steps)[len(steps) // 2]
            # a flip: one frame far above the rest of a segment long enough to tell (a 1-2 frame move is just quick)
            flip = len(steps) >= 4 and worst > 45.0 and worst > 3.0 * max(typical, 1.0)
            problems.append(dict({"field": "payload.keys", "reason": "too_fast",
                                  "message": f"The arm would turn {worst:.0f} degrees in one frame (at most "
                                             f"{MAX_STEP_DEG:.0f}): too fast to read, it would pop.",
                                  "seconds": t_at, "bone": bone, "step_deg": round(worst, 1),
                                  "max_step_deg": MAX_STEP_DEG, "between_keys": key_index(seg),
                                  "kind": "flip" if flip else "speed",
                                  "action": ("one frame flips (the elbow swaps sides): change the elbow of a key "
                                             "around it" if flip else
                                             "give that move more time (keys farther apart, or longer in_seconds/"
                                             "out_seconds)")},
                                 fixes=_speed_fixes(seg, worst, flip, ext, keys, first_real, has_out, times)))
        if problems:
            raise _refusal(problems)
        # 3b. the body, only where the arm comes close to it (bones as capsules first, the mesh there)
        if meshes:
            radius = _bone_radii(arm, meshes, dominant)
            body_bones = [b for b in radius if b not in not_body and b in pbs]
            r_arm = max([radius[b] for b in radius if b in segments], default=0.15 * reach)
            margin = 0.05 * reach
            hits_by_seg: dict[int, dict[str, Any]] = {}
            for smp in samples:
                if smp["edge"]:
                    continue
                pose = smp["pose"]
                sh, el, wr = smp["pts"]
                near = False
                # the upper arm (past the shoulder joint, which always touches the chest) and the forearm as they will be
                for a0_, a1_ in ((sh.lerp(el, 0.3), el), (el, wr)):
                    for bb in body_bones:
                        b0_, b1_ = _bone_seg(pose, bones, bb)
                        if _seg_dist(a0_, a1_, b0_, b1_) < r_arm + radius[bb] + margin:
                            near = True
                            break
                    if near:
                        break
                if not near:
                    continue
                t = smp["t"]
                _frame(scene, t)
                kept = {b: pbs[b].matrix_basis.copy() for b in chain}
                try:
                    own = crossings()
                    for b in chain:
                        _set_rotation(pbs[b], _basis_q(pbs[b]) @ Quaternion(smp["d"][b]))
                    bpy.context.view_layer.update()
                    checked.append(t)
                    new = {a_: sorted(b_ - own.get(a_, set())) for a_, b_ in crossings().items()}
                    new = {a_: b_ for a_, b_ in new.items() if b_}
                    if new and smp["seg"] not in hits_by_seg:
                        seg_bone = next(iter(new))
                        ki = key_index(smp["seg"])
                        kfix = ki[1] if smp["seg"] + 1 - first_real < len(keys) else ki[0]
                        hits_by_seg[smp["seg"]] = {
                            "field": "payload.keys", "reason": "arm_into_body", "message": "The arm would pass through the body.",
                            "seconds": round(t, 4), "arm_part": seg_bone, "body_parts": new[seg_bone][:6],
                            "between_keys": ki,
                            "action": "move the hand or the elbow away from the body (more out or forward), or add a "
                                      "key that goes around it",
                            "fixes": [{"set": {f"keys[{kfix}].elbow": n_}, "why": f"elbow '{n_}' keeps the arm off the body"}
                                      for n_ in ("out", "back") if armpose.ELBOWS[n_] != tuple(keys[kfix]["elbow"])]}
                finally:
                    for b, m in kept.items():
                        pbs[b].matrix_basis = m
                    bpy.context.view_layer.update()
            problems.extend(hits_by_seg[s_] for s_ in sorted(hits_by_seg))
        # 3c. schema 1.21: the hand never goes into an object of the scene (a cup, a table) on its way: a palm_on key
        #     touches its object, it does not enter it
        problems.extend(_hand_into_objects(samples, keys, first_real, key_index))
        # 3d. schema 1.23: one hand never goes through the other (a clap meets, it does not cross)
        problems.extend(_hand_into_hand(samples, key_index))
        if problems:  # the body, the objects and the other hand at once
            raise _refusal(problems)
    finally:
        for con in muted:
            con.mute = False
        _attach_mod.set_muted(request["character_id"], False)
        scene.frame_set(saved)
    return {"chain": chain, "rotation_modes": {b: pbs[b].rotation_mode for b in chain}, "deltas": deltas,
            "report": {"arm_length": round(reach * scale, 5), "max_wrist_error": round(max(wrist_err, default=0.0), 6),
                       "max_elbow_error_deg": round(max(elbow_err, default=0.0), 3),
                       "forearm_twist_deg": [round(min(twists, default=0.0), 1), round(max(twists, default=0.0), 1)],
                       "max_step_deg_per_frame": round(max_step["deg"], 2),
                       "body_checked_samples": len(checked), "samples": len(times), "chest": chest.name if chest else None,
                       "followers_not_body": sorted(followers)[:20], "measured_on": "evaluated_pose",
                       "forward_world": [round(c, 6) for c in (mw.to_3x3() @ fwd0).normalized()],
                       **({"palm_on": palm_reports} if palm_reports else {}),
                       **({"held": [dict({"object": o_,
                                          "keys": sorted([x_ for x_ in held_reports if x_["object"] == o_],
                                                         key=lambda x_: x_["key"])},
                                         **({"max_tilt_deg": round(held_max[o_][0], 1),
                                             "at": round(held_max[o_][1], 4)} if o_ in held_max else {}))
                                    for o_ in sorted(set(held_max) | {x_["object"] for x_ in held_reports})]}
                          if (held_max or held_reports) else {})}}
