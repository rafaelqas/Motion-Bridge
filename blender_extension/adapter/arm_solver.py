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
from typing import Any

import bpy
from mathutils import Matrix, Quaternion, Vector

from ..vendor_core.motionbridge_core import armpose
from ..vendor_core.motionbridge_core.errors import MBError
from mathutils.bvhtree import BVHTree

from .aim_solver import _deforming_meshes, _dominant_groups
from .look_solver import _basis_q, _set_rotation
from .rig_inspector import armature_object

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
    # helpers: bones driven by constraints (a robot's pistons), with what hangs from them, never flesh
    helpers = set()
    for pb in pbs:
        if any(not c.mute and c.influence > 0 for c in pb.constraints):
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

    def crossings() -> dict[str, set[str]]:
        """Per arm segment bone, the body bones whose surface it intersects at the current pose."""
        dg = bpy.context.evaluated_depsgraph_get()
        av, ap, aowner, bv, bp, bowner = [], [], [], [], [], []
        for mo in meshes:
            dom = dominant[mo.name]
            ev = mo.evaluated_get(dg)
            me = ev.to_mesh()
            try:
                if len(me.vertices) != len(dom):
                    continue
                m = ev.matrix_world
                co = [m @ v.co for v in me.vertices]
                amap, bmap = {}, {}
                for poly in me.polygons:
                    g = dom[poly.vertices[0]]
                    if g in segments and all(dom[i] in segments for i in poly.vertices):
                        idx = [amap.setdefault(i, len(av) + len(amap)) for i in poly.vertices]
                        ap.append(idx)
                        aowner.append(g)
                    elif g is not None and g not in not_body and all(dom[i] not in not_body for i in poly.vertices):
                        idx = [bmap.setdefault(i, len(bv) + len(bmap)) for i in poly.vertices]
                        bp.append(idx)
                        bowner.append(g)
                av.extend(co[i] for i in sorted(amap, key=amap.get))
                bv.extend(co[i] for i in sorted(bmap, key=bmap.get))
            finally:
                ev.to_mesh_clear()
        if not ap or not bp:
            return {}
        out: dict[str, set[str]] = {}
        for ia, ib in BVHTree.FromPolygons(av, ap).overlap(BVHTree.FromPolygons(bv, bp)):
            out.setdefault(aowner[ia], set()).add(bowner[ib])
        return out

    muted = []
    for b in chain:
        con = pbs[b].constraints.get(LAYER)
        if con is not None and not con.mute:
            con.mute = True
            muted.append(con)
    saved = scene.frame_current
    deltas, wrist_err, elbow_err, twists, checked = [], [], [], [], []
    max_step = {"deg": 0.0, "at": None}
    try:
        # 1. per key: the wrist offset (a point becomes an offset at its time) and the hand in the chest frame
        offsets, key_orient = [], []
        for i, k in enumerate(keys):
            field = f"payload.keys[{i}]"

            def refuse(reason: str, message: str, action: str, **extra: Any) -> None:
                raise MBError("INVALID_PARAMETER", message, dict({"field": field, "reason": reason, "key": i,
                                                                  "seconds": k["seconds"], "action": action}, **extra))

            _frame(scene, k["seconds"])
            f, o, u, B = chest_frame()
            sh = pbs[upper.name].head.copy()
            if "point" in k:
                rel = (to_arm @ Vector(k["point"]) - sh) / reach
                off = Vector((rel.dot(f), rel.dot(o), rel.dot(u)))
            else:
                off = Vector(k["hand"])
            d = off.length * reach
            if d > reach * 1.0005:
                refuse("hand_out_of_reach", "The wrist would be farther than the arm reaches.",
                       "bring the hand closer (|hand| <= 1 arm length)", distance=round(off.length, 4))
            if d < min_d * 0.999:
                refuse("elbow_overfolded", "The wrist would be closer to the shoulder than the elbow can fold.",
                       "move the hand farther from the shoulder", distance=round(off.length, 4),
                       min_distance=round(min_d / reach, 4))
            offsets.append(off)
            wrist = sh + B @ off * reach
            axis = (wrist - sh).normalized()
            e = elbow_dir(axis, B, Vector(k["elbow"]), strict=True)
            if e is None:
                refuse("elbow_along_arm", "The elbow direction lies along the arm: it does not say where the elbow goes.",
                       "point the elbow across the arm (for a raised arm: out or back)")
            dist = min(d, 0.999 * reach)
            cos_a = (len_u ** 2 + dist ** 2 - len_l ** 2) / (2 * len_u * dist)
            ang = math.acos(max(-1.0, min(1.0, cos_a)))
            elbow = sh + axis * (len_u * math.cos(ang)) + e * (len_u * math.sin(ang))
            up_dir = (elbow - sh).normalized()
            if up_dir.dot(-f) > math.cos(math.radians(BACK_CONE_DEG)):
                refuse("shoulder_beyond_range", "The upper arm would point straight back, beyond the shoulder.",
                       "bring the hand more forward or change elbow_deg")
            fa = (wrist - elbow).normalized()
            neutral = s * axis.cross(e)
            if neutral.length < 1e-6:
                neutral = s * fa.cross(e)
            want = neutral if k["palm"] == "neutral" else palm_vec[k["palm"]](f, o, u)
            if _perp(want, fa).length < math.sin(math.radians(15.0)):
                refuse("palm_along_forearm", "The palm would face along the forearm: no forearm twist does that.",
                       "use another palm, or bend the wrist (wrist_bend_deg)")
            n = _perp(want, fa).normalized()
            twist = s * _signed_angle(neutral, n, fa)
            if abs(twist) > MAX_TWIST_DEG:
                refuse("forearm_twisted", f"That palm needs {abs(twist):.0f} degrees of forearm twist "
                       f"(at most {MAX_TWIST_DEG:.0f} from thumb-up).", "change palm or elbow_deg",
                       twist_deg=round(twist, 1), max_twist_deg=MAX_TWIST_DEG)
            a = fa.copy()
            bend, side_ = k["wrist_bend_deg"], k["wrist_side_deg"]
            if abs(bend) > 1e-9:
                q = Quaternion(a.cross(n), math.radians(bend))
                a, n = q @ a, q @ n
            if abs(side_) > 1e-9:
                q = Quaternion(n, math.radians(-s * side_))
                a = q @ a
            r_hand = _frame_of(a, n) @ rest_basis_inv @ rest_hand  # armature space
            key_orient.append((hinge.forearm_frame(sh, elbow, sh + axis * dist, e).inverted() @ r_hand).to_quaternion())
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
                        "elbow": k["elbow"], "orient": q})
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

        def note_step(qs, prev, dt_frames, t):
            for b in chain:
                step = math.degrees(qs[b].rotation_difference(prev[b]).angle)
                step = min(step, 360.0 - step) / max(dt_frames, 1e-9)
                if step > max_step["deg"]:
                    max_step.update(deg=step, at=(round(t, 4), b))

        # without a way in, the first key must not jump from the frame before it as animated (with one, the window's
        # first sample is the animation itself, and the animation's own jumps are not this arm's)
        prev_q, prev_t = None, None
        if first_real == 0:
            _frame(scene, times[0] - 1.0 / rate)
            prev_q, prev_t = world_q(), times[0] - 1.0 / rate
        # 3. per sample: the wrist along an arc about the shoulder (direction slerped, distance eased), the elbow and
        #    the hand interpolated, solved, applied and measured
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
            solved = hinge.solve(pose, sh, elbow_pt, sh + axis * dist, e, r_hand, (c["tu"], c["tl"]))
            d = {b: list(_basis_q(pbs[b]).inverted() @ solved[b]) for b in chain}
            edge = (t == times[0] and first_real == 1) or (t == times[-1] and not hold and ext[-1]["seconds"] == t
                                                             and t > keys[-1]["seconds"])
            if edge:  # the window's edges are the animation itself: exactly no change (no solver round-off)
                d = {b: [1.0, 0.0, 0.0, 0.0] for b in chain}
            deltas.append(d)
            between = keys[0]["seconds"] - 1e-6 <= t <= keys[-1]["seconds"] + 1e-6
            kept = {b: pbs[b].matrix_basis.copy() for b in chain}
            own = crossings() if meshes and not edge else None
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
                # the arm must stay outside the body: no deeper than its own animation already is here
                if own is not None:
                    new = {a_: sorted(b_ - own.get(a_, set())) for a_, b_ in crossings().items()}
                    new = {a_: b_ for a_, b_ in new.items() if b_}
                    checked.append(t)
                    if new:
                        seg_bone = next(iter(new))
                        raise MBError("INVALID_PARAMETER", "The arm would pass through the body.",
                                      {"field": "payload.keys", "reason": "arm_into_body", "seconds": round(t, 4),
                                       "arm_part": seg_bone, "body_parts": new[seg_bone][:6],
                                       "between_keys": key_index(seg),
                                       "action": "move the hand or the elbow away from the body (more out or "
                                                 "forward), or add a key that goes around it"})
                qs = world_q()
                if prev_q is not None and t > prev_t:
                    note_step(qs, prev_q, (t - prev_t) * rate, t)
                if TRACE:
                    print("ARMDBG", round(t, 4), "tw", round(math.degrees(c["tu"]), 1), round(math.degrees(c["tl"]), 1),
                          "e", [round(x_, 2) for x_ in e], "seg", seg, round(ou, 3), "steps",
                          None if prev_q is None else {b: round(math.degrees(qs[b].rotation_difference(prev_q[b]).angle), 1)
                                                       for b in chain})
                prev_q, prev_t = qs, t
            finally:
                for b, m in kept.items():
                    pbs[b].matrix_basis = m
                bpy.context.view_layer.update()
        if not hold and ext[-1]["seconds"] <= keys[-1]["seconds"]:  # no way out: the frame after must not jump
            _frame(scene, times[-1] + 1.0 / rate)
            note_step(world_q(), prev_q, 1.0, times[-1] + 1.0 / rate)
        if max_step["deg"] > MAX_STEP_DEG:
            t_at, bone = max_step["at"]
            seg, _u = armpose.orientation_u(ext, min(t_at, times[-1]))
            raise MBError("INVALID_PARAMETER", f"The arm would turn {max_step['deg']:.0f} degrees in one frame "
                          f"(at most {MAX_STEP_DEG:.0f}): too fast to read, it would pop.",
                          {"field": "payload.keys", "reason": "too_fast", "seconds": t_at, "bone": bone,
                           "step_deg": round(max_step["deg"], 1), "max_step_deg": MAX_STEP_DEG,
                           "between_keys": key_index(seg),
                           "action": "give that move more time (keys farther apart, or longer in_seconds/out_seconds)"})
    finally:
        for con in muted:
            con.mute = False
        scene.frame_set(saved)
    return {"chain": chain, "rotation_modes": {b: pbs[b].rotation_mode for b in chain}, "deltas": deltas,
            "report": {"arm_length": round(reach * scale, 5), "max_wrist_error": round(max(wrist_err, default=0.0), 6),
                       "max_elbow_error_deg": round(max(elbow_err, default=0.0), 3),
                       "forearm_twist_deg": [round(min(twists, default=0.0), 1), round(max(twists, default=0.0), 1)],
                       "max_step_deg_per_frame": round(max_step["deg"], 2),
                       "body_checked_samples": len(checked), "chest": chest.name if chest else None,
                       "followers_not_body": sorted(followers)[:20], "measured_on": "evaluated_pose",
                       "forward_world": [round(c, 6) for c in (mw.to_3x3() @ fwd0).normalized()]}}
