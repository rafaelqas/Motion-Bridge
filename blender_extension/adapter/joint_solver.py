"""pose_joints / read_joints (schema 1.19): the body as sliders, on the evaluated scene.

Every joint is read and set as a few angles measured from a *neutral* body: standing straight, arms and legs
hanging straight down, feet pointing forward. The neutral comes from the rig itself (each limb bone turned the
least from its rest direction to straight down), so "arms down" is 0 on any rig, whatever its rest pose (a T-pose
arm reads ``out`` 90).

* limb (upper arm, thigh) and hand: ``forward`` / ``out`` tilt the bone from hanging (together: diagonally, by
  sqrt(f^2 + o^2)), ``twist`` turns it about itself (+ outward);
* hinge (forearm, shin): ``bend`` (0 straight; the elbow folds forward, the knee back) and ``twist`` (forearm);
* chain (spine, neck, head) and pelvis: ``forward`` (bend), ``side`` (+ toward the character's left) and ``twist``
  (+ toward the left), shared along the chain; the pelvis also ``shift_forward`` / ``shift_left`` / ``shift_up``
  (leg lengths, from where it stands in the rest pose);
* foot: ``up`` (+ toes up) and ``out`` (+ toes outward); clavicle: ``up`` and ``forward``.

Each joint is turned in the frame its parent carries (the forearm's bend follows the upper arm). Legs the rig moves
with IK (an IK target outside the leg, a pole) get their target and pole moved so the IK lands on the same pose.

Declared contacts pin a foot where it is when the contact starts: the leg is solved to keep it there whatever the
sliders do above it. Verified on the evaluated pose at every sample, and returned as problems (the engine turns them
into fixes): a contact that slips or a leg that cannot reach, a foot under the ground, a knee bending backwards,
the body off its support, an arm or a leg inside the body, a bone turning more than 30 degrees in a frame.
"""

from __future__ import annotations

import math
from typing import Any

import bpy
from mathutils import Matrix, Quaternion, Vector

from ..vendor_core.motionbridge_core.errors import MBError
from . import limb
from .hips_solver import _leg_mode
from .reach_layer import held_delta
from .rig_inspector import armature_object
from .walk_solver import _seg_dist

LAYER = "MB_reach"
AXES = {"pelvis": ("forward", "side", "twist", "shift_forward", "shift_left", "shift_up"),
        "chain": ("forward", "side", "twist"), "limb": ("forward", "out", "twist"), "hand": ("forward", "out", "twist"),
        "hinge": ("bend", "twist"), "foot": ("up", "out"), "clavicle": ("up", "forward")}
MAX_STEP_DEG = 30.0
SLIP_TOL = 0.01  # leg lengths a pinned foot may move
GROUND_TOL = 0.01  # leg lengths a foot point may go under where it stands at rest
SEAT_TOL = 0.003  # leg lengths of gap the skin may keep above a seat
OBJ_TOL = 0.01  # leg lengths the skin may go into a scene object (a graze while it settles) before it counts
SUPPORT_TOL = 0.3  # leg lengths the hips may be off the feet that carry the body
INTO_BODY = 0.6  # capsules closer than this share of their radii are inside each other


def _frame(scene, t: float) -> None:
    f = scene.frame_start + t * scene.render.fps / scene.render.fps_base
    scene.frame_set(int(math.floor(f)), subframe=f - math.floor(f))


def _q(m: Matrix) -> Quaternion:
    return m.to_3x3().normalized().to_quaternion()


def _signed(q: Quaternion, axis: Vector) -> float:
    """The angle (degrees) of a rotation about ``axis`` (its component along it)."""
    v = Vector((q.x, q.y, q.z))
    return math.degrees(2.0 * math.atan2(v.dot(axis), q.w))


class Body:
    """The joint frames of one character: neutral orientations, slider axes, the legs' IK."""

    def __init__(self, arm: bpy.types.Object, request: dict[str, Any]) -> None:
        self.arm = arm
        bones, pbs = arm.data.bones, arm.pose.bones
        up = (arm.matrix_world.inverted().to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized()
        fwd = Vector(request["forward"])
        fwd = (fwd - up * fwd.dot(up)).normalized()
        self.up, self.fwd, self.left = up, fwd, up.cross(fwd)
        self.joints = request["joints"]  # [{name, type, side, bones, hinge}] parents first
        for j in self.joints:
            for b in j["bones"]:
                if b not in pbs:
                    raise MBError("INVALID_PARAMETER", f"Bone {b!r} not found.", {"bone": b, "joint": j["name"]})
        self.kind = {b: j for j in self.joints for b in j["bones"]}
        self.legs = request.get("legs") or {}
        self.pelvis = request.get("pelvis")
        self.leg_mode, self.effector, self.pole = {}, {}, {}
        self.anat: dict[str, str] = {}  # anatomical parent where the rig's parent is a control (an IK foot)
        for side, (thigh, shin, foot) in self.legs.items():
            mode = _leg_mode(arm, self.pelvis, [thigh, shin, foot]) if self.pelvis else "solved"
            self.leg_mode[side] = mode
            if mode != "solved":
                con = next((c for c in pbs[shin].constraints if c.type == "IK" and not c.mute and c.influence > 0.5), None)
                if con is not None and con.target == arm and con.subtarget in pbs:
                    self.effector[side] = con.subtarget
                    if con.pole_target == arm and con.pole_subtarget in pbs:
                        self.pole[side] = con.pole_subtarget
            if bones[foot].parent is None or bones[foot].parent.name != shin:
                self.anat[foot] = shin
        self.leg_len = sum((bones[s].head_local - bones[t].head_local).length + (bones[f].head_local - bones[s].head_local).length
                           for t, s, f in self.legs.values()) / max(1, len(self.legs)) or 1.0
        if not self.legs:  # no legs: the shifts are in units of the body's height from the pelvis to the head
            self.leg_len = max((b.head_local - bones[self.pelvis].head_local).length for b in bones) if self.pelvis else 1.0
        # neutral orientation of every bone (armature space): rest, with each limb turned the least to hang down
        self.rest3 = {b.name: b.matrix_local.to_3x3().normalized() for b in bones}
        self.N: dict[str, Matrix] = {}
        for b in bones:
            self._neutral(b.name)
        # rest heights of the foot points (the ground they stand on) and the knee's side
        self.toe = {side: limb.toe_point(arm, foot) for side, (_t, _s, foot) in self.legs.items()}
        self.h0 = {}
        self.knee_sign = {}
        for side, (thigh, shin, foot) in self.legs.items():
            tb, end = self.toe[side]
            toe_rest = bones[tb].head_local if end == "head" else bones[tb].tail_local
            self.h0[side] = (bones[foot].head_local.dot(up), toe_rest.dot(up))
            front = limb.front(bones[foot].head_local, toe_rest, up, fwd)
            self.knee_sign[side] = 1.0  # the knee bends toward the toes
            self.knee_sign[side] = limb.knee_sign(bones[thigh].head_local, bones[shin].head_local, bones[foot].head_local,
                                                  front, (bones[shin].head_local - bones[thigh].head_local).length) or 1.0

    def parent(self, name: str) -> str | None:
        if name in self.anat:
            return self.anat[name]
        p = self.arm.data.bones[name].parent
        return p.name if p is not None else None

    def _neutral(self, name: str) -> Matrix:
        if name in self.N:
            return self.N[name]
        p = self.parent(name)
        carried = (self._neutral(p) @ self.rest3[p].inverted() @ self.rest3[name]) if p else self.rest3[name].copy()
        j = self.kind.get(name)
        if j is not None and j["type"] in ("limb", "hinge", "hand"):
            d = carried @ Vector((0.0, 1.0, 0.0))
            carried = d.rotation_difference(-self.up).to_matrix() @ carried
        self.N[name] = carried
        return carried

    # ---------------------------------------------------------------- sliders <-> rotations (in the neutral frame)
    def _frame_axes(self, j: dict[str, Any]) -> dict[str, Vector]:
        s = -1.0 if j["side"] == "right" else 1.0
        up, fwd, left = self.up, self.fwd, self.left
        t = j["type"]
        if t in ("limb", "hand"):
            d0 = -up
            return {"forward": d0.cross(fwd), "out": d0.cross(left * s), "twist": up * s}
        if t == "hinge":
            d0 = -up
            back = j.get("hinge") == "back"
            return {"bend": d0.cross(-fwd if back else fwd), "twist": up * s}
        if t in ("chain", "pelvis"):
            return {"forward": up.cross(fwd), "side": up.cross(left), "twist": up}
        if t == "foot":
            return {"up": fwd.cross(up), "out": fwd.cross(left * s)}
        if t == "clavicle":
            d0 = left * s
            return {"up": d0.cross(up), "forward": d0.cross(fwd)}
        raise MBError("INVALID_PARAMETER", f"Unknown joint type {t!r}.", {"joint": j["name"]})

    def rotation(self, j: dict[str, Any], vals: dict[str, float]) -> Quaternion:
        ax = self._frame_axes(j)
        names = [a for a in ax if a != "twist"]
        w = Vector()
        for a in names:
            w += ax[a] * math.radians(vals.get(a, 0.0))
        swing = Quaternion(w.normalized(), w.length) if w.length > 1e-12 else Quaternion()
        twist = Quaternion(ax["twist"], math.radians(vals.get("twist", 0.0))) if "twist" in ax else Quaternion()
        return swing @ twist

    def sliders(self, j: dict[str, Any], q: Quaternion) -> tuple[dict[str, float], float]:
        """Slider values of a rotation (the neutral frame's), and how far it is off the joint's own axes (a hinge
        bent sideways), in degrees."""
        ax = self._frame_axes(j)
        out: dict[str, float] = {}
        if q.w < 0:
            q = -q
        if "twist" in ax:
            t = ax["twist"]
            v = Vector((q.x, q.y, q.z))
            tw = Quaternion((q.w, *(t * v.dot(t))))
            tw = tw.normalized() if tw.magnitude > 1e-12 else Quaternion()
            out["twist"] = _signed(tw, t)
            q = q @ tw.inverted()
        axis, angle = q.to_axis_angle()
        if angle > math.pi:
            angle -= 2 * math.pi
        w = axis * angle
        rest = w.copy()
        for a, v in ax.items():
            if a == "twist":
                continue
            out[a] = math.degrees(w.dot(v.normalized()))
            rest -= v.normalized() * w.dot(v.normalized())
        return out, math.degrees(rest.length)


def _pose_q(m: Matrix) -> Quaternion:
    return m.to_3x3().normalized().to_quaternion()


def _solve_leg(H: Vector, A: Vector, l1: float, l2: float, knee_dir: Vector) -> tuple[Vector, float]:
    """Knee of a two-bone leg from hip H to ankle A bending toward ``knee_dir``; and how much too far A is."""
    d = (A - H).length
    short = max(0.0, d - 0.999 * (l1 + l2))
    d = max(1e-6, min(d, 0.999 * (l1 + l2)))
    ax = (A - H).normalized()
    n = knee_dir - ax * knee_dir.dot(ax)
    n = n.normalized() if n.length > 1e-9 else ax.orthogonal().normalized()
    cos_a = max(-1.0, min(1.0, (l1 * l1 + d * d - l2 * l2) / (2 * l1 * d)))
    a = math.acos(cos_a)
    return H + ax * (l1 * math.cos(a)) + n * (l1 * math.sin(a)), short


def _hull_dist(p: Vector, pts: list[Vector]) -> tuple[float, Vector]:
    """Distance (2D, already flat) from p to the convex hull of pts, and the nearest point of it."""
    pts = sorted({(round(q.x, 9), round(q.y, 9)) for q in pts})
    if len(pts) == 1:
        c = Vector((pts[0][0], pts[0][1], 0.0))
        return (p - c).length, c

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lower, upper = [], []
    for q in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], q) <= 0:
            lower.pop()
        lower.append(q)
    for q in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], q) <= 0:
            upper.pop()
        upper.append(q)
    hull = lower[:-1] + upper[:-1]
    pp = (p.x, p.y)
    if len(hull) >= 3 and all(cross(hull[i], hull[(i + 1) % len(hull)], pp) >= 0 for i in range(len(hull))):
        return 0.0, p.copy()
    best, near = 1e18, p.copy()
    for i in range(len(hull)):
        a = Vector((*hull[i], 0.0))
        b = Vector((*hull[(i + 1) % len(hull)], 0.0))
        ab = b - a
        u = max(0.0, min(1.0, (p - a).dot(ab) / ab.length_squared)) if ab.length_squared > 1e-18 else 0.0
        c = a + ab * u
        if (p - c).length < best:
            best, near = (p - c).length, c
    return best, near


# share of the body's mass per joint family (rough adult proportions; arms and legs per side)
MASS = {"pelvis": 0.14, "spine": 0.30, "neck": 0.02, "head": 0.07, "clavicle": 0.01, "upper_arm": 0.028,
        "forearm": 0.016, "hand": 0.006, "thigh": 0.10, "shin": 0.045, "foot": 0.015}


def _mass_table(table: list[dict[str, Any]], pbs) -> list[tuple[str, float]]:
    out = []
    for j in table:
        fam = next((f for f in sorted(MASS, key=len, reverse=True) if j["name"] == f or j["name"].startswith(f + "_")), None)
        bones_ = [b for b in j.get("bones", []) if b in pbs]
        if fam is None or not bones_:
            continue
        for b in bones_:
            out.append((b, MASS[fam] / len(bones_)))
    return out if any(w for _b, w in out) else []


def _mass_center(pbs, mass: list[tuple[str, float]]) -> Vector:
    tot, c = 0.0, Vector()
    for b, w in mass:
        c += (pbs[b].head + pbs[b].tail) * 0.5 * w
        tot += w
    return c / tot


def _sliders_of(body: Body, bones, B: dict[str, Matrix], j: dict[str, Any]) -> tuple[dict[str, float], float]:
    """A joint's slider values in a pose (``B``: armature-space matrices of every bone)."""
    first, last = j["bones"][0], j["bones"][-1]
    p = body.parent(first)
    dev = (B[p].to_3x3().normalized() @ body.N[p].inverted()) if p else Matrix.Identity(3)
    q = (dev.inverted() @ B[last].to_3x3().normalized() @ body.N[last].inverted()).to_quaternion()
    vals, off = body.sliders(j, q)
    if j["type"] == "pelvis":
        par = bones[first].parent
        rest_pos = ((B[par.name] @ par.matrix_local.inverted() @ bones[first].matrix_local).translation if par
                    else bones[first].head_local.copy())
        dev_r = (B[par.name].to_3x3().normalized() @ body.N[par.name].inverted()) if par else Matrix.Identity(3)
        sh = dev_r.inverted() @ (B[first].translation - rest_pos) / body.leg_len
        vals.update({"shift_forward": sh.dot(body.fwd), "shift_left": sh.dot(body.left), "shift_up": sh.dot(body.up)})
    return vals, off


class _Skin:
    """The deformed mesh at the current pose, split by the bone each vertex follows (built when a capsule check
    says two parts come close; the mesh decides)."""

    def __init__(self, arm, meshes) -> None:
        from .aim_solver import _dominant_groups
        self.parts: dict[str, tuple[list[Vector], list[tuple[int, ...]]]] = {}
        dg = bpy.context.evaluated_depsgraph_get()
        to_arm = arm.matrix_world.inverted()
        for mo in meshes:
            dom = _dominant_groups(mo)
            ev = mo.evaluated_get(dg)
            me = ev.to_mesh()
            try:
                if len(me.vertices) != len(dom):
                    continue
                m = to_arm @ ev.matrix_world
                co = [m @ v.co for v in me.vertices]
                for poly in me.polygons:
                    g = dom[poly.vertices[0]]
                    if g is None or not all(dom[i] == g for i in poly.vertices):
                        continue
                    verts, polys = self.parts.setdefault(g, ([], []))
                    base = len(verts)
                    verts.extend(co[i] for i in poly.vertices)
                    polys.append(tuple(range(base, base + len(poly.vertices))))
            finally:
                ev.to_mesh_clear()
        self._bvh: dict[str, Any] = {}

    def bvh(self, g: str):
        from mathutils.bvhtree import BVHTree
        if g not in self._bvh:
            part = self.parts.get(g)
            self._bvh[g] = BVHTree.FromPolygons(*part) if part and part[1] else None
        return self._bvh[g]

    def overlap(self, a: str, b: str) -> bool:
        ta, tb = self.bvh(a), self.bvh(b)
        return bool(ta and tb and ta.overlap(tb))


def solve(request: dict[str, Any]) -> dict[str, Any]:
    arm = armature_object(request["character_id"])
    scene = bpy.context.scene
    bones, pbs = arm.data.bones, arm.pose.bones
    body = Body(arm, request)
    up, fwd, left, L = body.up, body.fwd, body.left, body.leg_len
    times = request["times"]
    values = request["values"]  # per time: {joint: {axis: value}} (the keys, interpolated; only the axes given)
    weights = request["weights"]
    add = request.get("mode", "absolute") == "add"
    contacts = [c for c in request.get("contacts") or [] if "foot" in c]
    seats = [c for c in request.get("contacts") or [] if "seat" in c]  # schema 1.22: the hips resting on an object
    keep = set(request.get("keep_layer_bones") or ())
    rate = scene.render.fps / scene.render.fps_base
    joints = body.joints
    pelvis = body.pelvis
    legs = body.legs

    # what is written: the joints' bones; an IK leg writes its target and pole instead of the leg bones
    write: list[str] = []
    located: set[str] = set()
    for j in joints:
        for b in j["bones"]:
            side = next((s for s, leg in legs.items() if b in leg), None)
            if side is not None and side in body.effector:
                continue
            write.append(b)
    for c in contacts:
        side = c["foot"]
        if side in legs and side not in body.effector:
            write += [b for b in legs[side] if b not in write]
    if pelvis in write:
        located.add(pelvis)
    mentioned = {side for side in legs if any(b in body.kind for b in legs[side]) or any(c["foot"] == side for c in contacts)}
    ik_sides = {side for side in mentioned if side in body.effector}
    # a leg no key mentions keeps its foot where the animation underneath has it, whatever the hips do
    kept_feet = {side for side in legs if side not in mentioned and pelvis in body.kind}
    for side in sorted(kept_feet - set(body.effector)):  # an IK leg's target simply stays
        write += [b for b in legs[side] if b not in write]
    for side in sorted(ik_sides):
        e = body.effector[side]
        write.append(e)
        located.add(e)
        if side in body.pole:
            write.append(body.pole[side])
            located.add(body.pole[side])
        else:  # no pole: Blender's IK starts from the bones' own rotation; seed it with the pose
            write += [b for b in legs[side][:2] if b not in write]
    write = list(dict.fromkeys(write))

    muted = []
    for b in write:
        con = pbs[b].constraints.get(LAYER)
        if con is not None and not con.mute and b not in keep:
            con.mute = True
            muted.append(con)
    radii = None
    capsules_on = bool(request.get("check_body", True))
    if capsules_on:
        from .aim_solver import _deforming_meshes, _dominant_groups
        from .arm_solver import _bone_radii
        meshes = _deforming_meshes(arm)
        radii = _bone_radii(arm, meshes, {m.name: _dominant_groups(m) for m in meshes}) if meshes else {}
    torso = [b for j in joints if j["type"] in ("chain", "pelvis") for b in j["bones"]] + list(request.get("torso_bones") or [])
    torso = list(dict.fromkeys(torso))
    arms_ = request.get("arms") or {}  # {side: [upper, fore, hand]}

    # schema 1.22: seats the hips rest on, and the skin against the scene's objects
    wscale = arm.matrix_world.to_scale()[0] or 1.0
    cskin = objects = None
    seat_objs: dict[str, Any] = {}
    seat_report: dict[str, dict[str, Any]] = {}
    check_objects = bool(request.get("check_objects", request.get("check_body", True)))
    if seats or check_objects:
        from .aim_solver import _deforming_meshes as _dm
        from .seat import Seat, SceneObjects, Skin
        cmeshes = _dm(arm)
        cskin = Skin(cmeshes) if cmeshes else None
        if seats and cskin is None:
            raise MBError("SOLVER_FAILED", "A seat needs the character's skin: no mesh is deformed by this armature.",
                          {"reason": "no_skin"})
        seat_bones = set(request.get("seat_bones") or ())
        bone_joint = {b: j["name"] for j in (request.get("table") or joints) for b in j["bones"]}

        def part_of_bone(name):
            """The joint a skin bone belongs to (its own, or the nearest parent's)."""
            b = arm.data.bones.get(name) if name else None
            while b is not None and b.name not in bone_joint:
                b = b.parent
            return bone_joint[b.name] if b is not None else name
        for c in seats:
            ob = bpy.data.objects.get(c["seat"])
            if ob is None or ob.type != "MESH":
                raise MBError("INVALID_PARAMETER", f"No mesh object {c['seat']!r} to sit on.",
                              {"field": "payload.contacts", "seat": c["seat"]})
            seat_objs[c["seat"]] = Seat(ob, cskin, seat_bones, L * wscale)
        if check_objects and cskin is not None:
            objects = SceneObjects(request["character_id"], cmeshes, cskin.names)
            if not objects.objs:
                objects = None

    def seat_at(t: float):
        """(contact, weight, seated) of the seat contact around ``t``: weight 1 on the seat, eased over settle_seconds
        before it lands and after it gets up."""
        for c in seats:
            a_, b_ = float(c["from_seconds"]), float(c["to_seconds"])
            st = max(1e-6, float(c.get("settle_seconds", 0.3)))
            if a_ - 1e-6 <= t <= b_ + 1e-6:
                return c, 1.0, True
            if a_ - st < t < a_:
                u = (t - (a_ - st)) / st
                return c, u * u * (3 - 2 * u), False
            if b_ < t < b_ + st:
                u = 1.0 - (t - b_) / st
                return c, u * u * (3 - 2 * u), False
        # off the seat, before or after: the seat stays solid (the hips never go into it; a pose held on it stays on it)
        after = [c for c in seats if t >= float(c["to_seconds"])]
        if after:
            return max(after, key=lambda c: float(c["to_seconds"])), 0.0, False
        return (min(seats, key=lambda c: float(c["from_seconds"])), 0.0, False) if seats else None

    # the body's centre of mass (schema 1.22): a body leaning forward to sit keeps it over the feet with the hips behind
    mass = _mass_table(request.get("table") or [], pbs)

    saved = scene.frame_current
    deltas, locations = [], []
    problems: list[dict[str, Any]] = []
    errs, slips, ground_min, support_worst, knee_err, knee_off = [], [], [], [], [], []
    pins: dict[str, tuple[Vector, Matrix]] = {}
    prev_local: dict[str, Quaternion] = {}
    prev_t = None
    lengths = {side: ((bones[s].head_local - bones[t].head_local).length, (bones[f].head_local - bones[s].head_local).length)
               for side, (t, s, f) in legs.items()}

    def in_contact(side: str, t: float) -> bool:
        return any(c["foot"] == side and c["from_seconds"] - 1e-6 <= t <= c["to_seconds"] + 1e-6 for c in contacts)

    def joint_now(B: dict[str, Matrix], j: dict[str, Any]) -> tuple[dict[str, float], float]:
        return _sliders_of(body, bones, B, j)

    try:
        for k, t in enumerate(times):
            _frame(scene, t)
            B = {pb.name: pb.matrix.copy() for pb in pbs}
            def build(seat_up: float) -> tuple[dict[str, Matrix], dict[str, dict[str, float]], list[dict[str, Any]]]:
                """The pose of this sample (the hips ``seat_up`` leg lengths higher for a seat), and its problems."""
                T: dict[str, Matrix] = {}
                Fm: dict[str, Matrix] = {}
                found: list[dict[str, Any]] = []

                def F(name: str | None) -> Matrix:
                    if name is None:
                        return Matrix.Identity(4)
                    if name in T:
                        return T[name]
                    if name in Fm:
                        return Fm[name]
                    p = body.parent(name)
                    Fm[name] = (F(p) @ B[p].inverted() @ B[name]) if p is not None else B[name]
                    return Fm[name]

                now_vals: dict[str, dict[str, float]] = {}
                w = float(weights[k])
                for j in joints:
                    u, _off = joint_now(B, j)
                    given = values[k].get(j["name"], {})
                    vals = {}
                    for a in AXES[j["type"]]:
                        base = u.get(a, 0.0)
                        if a in given:
                            vals[a] = base + w * given[a] if add else base + w * (given[a] - base)
                        else:
                            vals[a] = base
                    if j["type"] == "pelvis" and seat_up:
                        vals["shift_up"] += seat_up
                    now_vals[j["name"]] = vals
                    total = body.rotation(j, vals)
                    n = len(j["bones"])
                    axis, angle = total.to_axis_angle()
                    if angle > math.pi:
                        angle -= 2 * math.pi
                    share = Quaternion(axis, angle / n) if abs(angle) > 1e-12 else Quaternion()
                    for b in j["bones"]:
                        p = body.parent(b)
                        dev = (F(p).to_3x3().normalized() @ body.N[p].inverted()) if p else Matrix.Identity(3)
                        o = dev @ share.to_matrix() @ body.N[b]
                        if b in body.anat:  # an IK foot: placed from the shin, not from its control
                            pos = (F(body.anat[b]) @ B[body.anat[b]].inverted() @ B[b]).translation
                        else:
                            par = bones[b].parent
                            pos = (F(par.name) @ B[par.name].inverted() @ B[b]).translation if par else B[b].translation
                        if j["type"] == "pelvis":
                            par = bones[b].parent
                            rest_pos = ((F(par.name) @ par.matrix_local.inverted() @ bones[b].matrix_local).translation if par
                                        else bones[b].head_local.copy())
                            dev_r = (F(par.name).to_3x3().normalized() @ body.N[par.name].inverted()) if par else Matrix.Identity(3)
                            pos = rest_pos + dev_r @ ((fwd * vals["shift_forward"] + left * vals["shift_left"] +
                                                      up * vals["shift_up"]) * L)
                        T[b] = Matrix.Translation(pos) @ o.to_4x4()
                        Fm.clear()  # what hangs below is carried from the new pose

                def plant(side: str, A: Vector, rot: Matrix) -> None:
                    thigh, shin, foot = legs[side]
                    cur_foot = F(foot).copy()
                    Ht, Kt = F(thigh).copy(), F(shin).copy()
                    H = Ht.translation
                    l1, l2 = (Kt.translation - H).length, (cur_foot.translation - Kt.translation).length
                    knee_dir = Kt.translation - H
                    ax_ = (cur_foot.translation - H)
                    if (knee_dir - ax_.normalized() * knee_dir.dot(ax_.normalized())).length < 0.05 * l1:
                        knee_dir = Ht.to_3x3() @ body.N[thigh].inverted() @ fwd  # straight: the thigh's own front
                    K, short = _solve_leg(H, A, l1, l2, knee_dir)
                    if short > SLIP_TOL * L:
                        found.append({"reason": "leg_out_of_reach", "seconds": round(t, 4), "foot": side,
                                         "planted": "contact" if side not in kept_feet else "kept",
                                         "short_by_leg": round(short / L, 4),
                                         "now": {"pelvis.shift_up": round(now_vals.get("pelvis", {}).get("shift_up", 0.0), 4)}})
                    r_th = (Kt.translation - H).rotation_difference(K - H)
                    o_th = r_th.to_matrix() @ Ht.to_3x3().normalized()
                    T[thigh] = Matrix.Translation(H) @ o_th.to_4x4()
                    shin_carried = T[thigh] @ Ht.inverted() @ Kt
                    foot_carried = T[thigh] @ Ht.inverted() @ cur_foot
                    r_sh = (foot_carried.translation - K).rotation_difference(A - K)
                    T[shin] = Matrix.Translation(K) @ (r_sh.to_matrix() @ shin_carried.to_3x3().normalized()).to_4x4()
                    T[foot] = Matrix.Translation(A) @ rot.to_4x4()
                    Fm.clear()

                # contacts: a pinned foot stays where it was when the contact began
                for side, (thigh, shin, foot) in legs.items():
                    if side in kept_feet:
                        if side not in body.effector:
                            plant(side, B[foot].translation.copy(), B[foot].to_3x3().normalized())
                        else:  # the rig's IK keeps the foot; the leg must still reach it (no stretching)
                            H, A = F(thigh).translation, B[foot].translation
                            reach = (B[shin].translation - B[thigh].translation).length + (A - B[shin].translation).length
                            short = (A - H).length - 0.999 * reach
                            if short > SLIP_TOL * L:
                                found.append({"reason": "leg_out_of_reach", "seconds": round(t, 4), "foot": side,
                                                 "planted": "kept", "short_by_leg": round(short / L, 4),
                                                 "now": {"pelvis.shift_up": round(now_vals.get("pelvis", {}).get("shift_up", 0.0), 4)}})
                        continue
                    if not in_contact(side, t):
                        pins.pop(side, None)
                        continue
                    if side not in pins:
                        cur = F(foot)
                        pin = cur.translation.copy()
                        if request.get("clamp_ground"):  # schema 1.20: a foot that starts a contact under the ground
                            tb_, end_ = body.toe[side]
                            toe_now = F(tb_).translation if end_ == "head" else F(tb_) @ Vector((0.0, bones[tb_].length, 0.0))
                            h_a, h_t = body.h0[side]
                            lift_ = max(0.0, h_a - pin.dot(up), h_t - toe_now.dot(up))
                            pin = pin + up * lift_
                        pins[side] = (pin, cur.to_3x3().normalized())
                        if pin == cur.translation:
                            continue
                    plant(side, *pins[side])

                # IK legs: the target carries the foot; the pole keeps the knee on the side it is
                for side in ik_sides:
                    thigh, shin, foot = legs[side]
                    e = body.effector[side]
                    T[e] = F(foot) @ B[foot].inverted() @ B[e]
                    if side in body.pole:
                        pl = body.pole[side]
                        Hb, Kb, Ab = B[thigh].translation, B[shin].translation, B[foot].translation
                        a_b = (Ab - Hb).normalized()
                        kb = (Kb - Hb) - a_b * (Kb - Hb).dot(a_b)
                        pv = (B[pl].translation - Hb)
                        along = pv.dot(a_b)
                        pb_ = pv - a_b * along
                        phi = kb.normalized().rotation_difference(pb_.normalized()) if kb.length > 1e-6 and pb_.length > 1e-6 else Quaternion()
                        H2, K2, A2 = F(thigh).translation, F(shin).translation, F(foot).translation
                        a2 = (A2 - H2).normalized()
                        k2 = (K2 - H2) - a2 * (K2 - H2).dot(a2)
                        if k2.length < 0.02 * L:
                            k2 = F(thigh).to_3x3() @ body.N[thigh].inverted() @ fwd
                            k2 = k2 - a2 * k2.dot(a2)
                        # the same turn about the leg as before, from the new knee direction
                        turn = Quaternion(a2, _signed(phi, a_b) * math.pi / 180.0) if kb.length > 1e-6 else Quaternion()
                        p2 = H2 + a2 * along + (turn @ k2.normalized()) * pb_.length
                        T[pl] = Matrix.Translation(p2) @ B[pl].to_3x3().normalized().to_4x4()
                for b in write:
                    if b not in T:
                        T[b] = F(b)
                return T, now_vals, found, F

            def applied_of(T: dict[str, Matrix], F) -> dict[str, Matrix]:
                out_: dict[str, Matrix] = {}
                for b in write:
                    par = bones[b].parent
                    M = (F(par.name) @ B[par.name].inverted() @ B[b]) if par is not None else B[b]
                    D = M.inverted() @ T[b]
                    if b in keep:  # held by an earlier operation: the layer's value is the hold, then this
                        hq, hl = held_delta(arm, b, scene.frame_start + t * rate)
                        D = Matrix.LocRotScale(hl, hq, None) @ D
                    out_[b] = D
                return out_

            def pose_on(ap: dict[str, Matrix]):
                kept_ = {b: pbs[b].matrix_basis.copy() for b in write}
                held_ = [pbs[b].constraints[LAYER] for b in write if b in keep and pbs[b].constraints.get(LAYER) is not None
                         and not pbs[b].constraints[LAYER].mute]
                for con in held_:  # the layer's whole value is applied below
                    con.mute = True
                for b in write:
                    pbs[b].matrix_basis = pbs[b].matrix_basis @ ap[b]
                bpy.context.view_layer.update()
                return kept_, held_

            def pose_off(st) -> None:
                kept_, held_ = st
                for b, m in kept_.items():
                    pbs[b].matrix_basis = m
                for con in held_:
                    con.mute = False
                bpy.context.view_layer.update()

            T, now_vals, found, F = build(0.0)
            seated = settling = False
            sc = seat_at(t)
            if sc is not None:
                c_, ws, seated = sc
                settling = 0.0 < ws < 1.0
                seat = seat_objs[c_["seat"]]

                def gap_of(T_, F_):
                    st = pose_on(applied_of(T_, F_))
                    try:
                        return seat.gap()
                    finally:
                        pose_off(st)
                gd = gap_of(T, F)
                g = gd["gap"]
                lift = 0.0
                if g is None:
                    if seated:
                        hips = sum((F(legs[s_][0]).translation for s_ in legs), Vector()) / max(1, len(legs))
                        top = seat.top_center()
                        miss = {}
                        if top is not None:
                            d_ = arm.matrix_world.inverted() @ top - hips
                            miss = {"forward": round(d_.dot(fwd) / L, 4), "left": round(d_.dot(left) / L, 4)}
                        pv = now_vals.get("pelvis", {})
                        found.append({"reason": "not_over_seat", "seconds": round(t, 4), "seat": c_["seat"], "shift": miss,
                                      "now": {"pelvis.shift_forward": round(pv.get("shift_forward", 0.0), 4),
                                              "pelvis.shift_left": round(pv.get("shift_left", 0.0), 4)}})
                else:
                    for _it in range(8):
                        if 0.0 <= g <= SEAT_TOL * L * wscale:
                            break
                        lift -= (g if g > 0 else g * 1.02) / (L * wscale)
                        T, now_vals, found, F = build(lift)
                        gd2 = gap_of(T, F)
                        if gd2["gap"] is None:
                            break
                        gd, g = gd2, gd2["gap"]
                    if not seated and lift < 0.0 and ws < 1.0:  # settling: lowered onto the seat gradually, lifted fully
                        lift *= ws
                        T, now_vals, found, F = build(lift)
                    if seated:
                        seat_report.setdefault(c_["seat"], {"worst_gap": 0.0, "hips_moved_leg": [0.0, 0.0], "on": {}})
                        r_ = seat_report[c_["seat"]]
                        part = part_of_bone(gd.get("bone"))
                        if part:
                            r_["on"][part] = r_["on"].get(part, 0) + 1
                        r_["worst_gap"] = max(r_["worst_gap"], abs(g) / wscale / L)
                        r_["hips_moved_leg"] = [min(r_["hips_moved_leg"][0], lift), max(r_["hips_moved_leg"][1], lift)]
                        if abs(g) > SEAT_TOL * 3 * L * wscale:
                            found.append({"reason": "seat_not_reached", "seconds": round(t, 4), "seat": c_["seat"],
                                          "gap_leg": round(g / wscale / L, 4)})
            problems.extend(found)

            d_rot: dict[str, list[float]] = {}
            d_loc: dict[str, list[float]] = {}
            applied = applied_of(T, F)
            for b in write:
                d_rot[b] = list(_q(applied[b]))
                if b in located:
                    d_loc[b] = [float(c) for c in applied[b].translation]
            deltas.append(d_rot)
            locations.append(d_loc)

            # verify on the evaluated pose
            base_feet = {}
            for side, (thigh, shin, foot) in legs.items():
                tb_, end_ = body.toe[side]
                toe_b = B[tb_].translation if end_ == "head" else B[tb_] @ Vector((0.0, bones[tb_].length, 0.0))
                h_a, h_t = body.h0[side]
                fr_b = limb.front(B[foot].translation, toe_b, up, fwd)
                base_feet[side] = (max(h_a - B[foot].translation.dot(up), h_t - toe_b.dot(up)) / L,
                                   limb.reversed_knee(B[thigh].translation, B[shin].translation, B[foot].translation, fr_b,
                                                      body.knee_sign[side], lengths[side][0]))
            base_pts = {}
            if capsules_on and radii:
                base_pts = {n: (B[n].translation.copy(), B[n] @ Vector((0.0, bones[n].length, 0.0))) for n in pbs.keys()
                            if n in radii}
            kept = {b: pbs[b].matrix_basis.copy() for b in write}
            held_on = [pbs[b].constraints[LAYER] for b in write if b in keep and pbs[b].constraints.get(LAYER) is not None
                       and not pbs[b].constraints[LAYER].mute]
            try:
                for con in held_on:  # the layer's whole value is applied below
                    con.mute = True
                for b in write:
                    pbs[b].matrix_basis = pbs[b].matrix_basis @ applied[b]
                bpy.context.view_layer.update()
                worst = 0.0
                for b in write:
                    if b in located and b != pelvis:
                        continue
                    if any(b in legs[s][:2] for s in ik_sides):
                        continue
                    e_ = _pose_q(pbs[b].matrix).rotation_difference(_pose_q(T[b])).angle
                    worst = max(worst, math.degrees(min(e_, 2 * math.pi - e_)))
                errs.append(worst)
                for side in ik_sides:
                    thigh, shin, foot = legs[side]
                    knee_err.append((pbs[foot].head - F(foot).translation).length / L)
                    knee_off.append((pbs[shin].head - F(shin).translation).length / L)
                for side, (thigh, shin, foot) in legs.items():
                    hip, knee, ank = pbs[thigh].head, pbs[shin].head, pbs[foot].head
                    toe = limb.toe_position(arm, body.toe[side])
                    if side in pins and in_contact(side, t):
                        slips.append((ank - pins[side][0]).length / L)
                    h_a, h_t = body.h0[side]
                    depth = max(h_a - ank.dot(up), h_t - toe.dot(up)) / L
                    ground_min.append(-depth)
                    if depth > GROUND_TOL and depth > base_feet[side][0] + GROUND_TOL:
                        problems.append({"reason": "foot_below_ground", "seconds": round(t, 4), "foot": side,
                                         "depth_leg": round(depth, 4), "in_contact": in_contact(side, t),
                                         "now": {"pelvis.shift_up": round(now_vals.get("pelvis", {}).get("shift_up", 0.0), 4)}})
                    front = limb.front(ank, toe, up, fwd)
                    if limb.reversed_knee(hip, knee, ank, front, body.knee_sign[side], lengths[side][0]) and not base_feet[side][1]:
                        problems.append({"reason": "knee_reversed", "seconds": round(t, 4), "foot": side})
                # the hips over the feet that carry the body
                carrying = [s for s in legs if in_contact(s, t) or s in kept_feet]
                if carrying and (contacts or kept_feet) and not seated and not settling:  # the seat carries the body (and catches it as it lands)
                    pts = []
                    for s in carrying:
                        for p_ in (pbs[legs[s][2]].head, limb.toe_position(arm, body.toe[s])):
                            pts.append(Vector((p_.dot(fwd), p_.dot(left), 0.0)))
                    hips = _mass_center(pbs, mass) if mass else sum((pbs[legs[s][0]].head for s in legs), Vector()) / len(legs)
                    hp = Vector((hips.dot(fwd), hips.dot(left), 0.0))
                    dist, near = _hull_dist(hp, pts)
                    support_worst.append(dist / L)
                    if dist > SUPPORT_TOL * L:
                        need = (near - hp) * (1.0 - SUPPORT_TOL * L / dist) / L
                        pv = now_vals.get("pelvis", {})
                        problems.append({"reason": "body_off_support", "seconds": round(t, 4), "off_by_leg": round(dist / L, 4),
                                         "shift": {"forward": round(need.x, 4), "left": round(need.y, 4)},
                                         "now": {"pelvis.shift_forward": round(pv.get("shift_forward", 0.0), 4),
                                                 "pelvis.shift_left": round(pv.get("shift_left", 0.0), 4)}})
                # arms into the torso, a leg into the other: capsules of the skin, new crossings only
                if capsules_on and radii:
                    def seg(n: str, from_u: float = 0.0) -> tuple[Vector, Vector]:
                        a_, b_ = pbs[n].head.copy(), pbs[n].tail.copy()
                        return a_.lerp(b_, from_u), b_

                    def bseg(n: str, from_u: float = 0.0) -> tuple[Vector, Vector]:
                        a_, b_ = base_pts[n]
                        return a_.lerp(b_, from_u), b_
                    pairs = []
                    for side, chain in arms_.items():
                        for i, n in enumerate(chain):
                            if n not in radii:
                                continue
                            for tb in torso:
                                if tb in radii:
                                    pairs.append((f"upper_arm_{side}", n, 0.3 if i == 0 else 0.0, tb))
                    if set(legs) == {"left", "right"}:
                        for a_ in legs["left"][:2]:
                            for b_ in legs["right"][:2]:
                                if a_ in radii and b_ in radii:
                                    pairs.append(("thigh_left", a_, 0.0, b_))
                    skin = None
                    for joint, n, fu, tb in pairs:
                        thr = INTO_BODY * (radii[n] + radii[tb])
                        d_new = _seg_dist(*seg(n, fu), *seg(tb))
                        d_old = _seg_dist(*bseg(n, fu), *bseg(tb)) if n in base_pts and tb in base_pts else 1e9
                        if d_new < (radii[n] + radii[tb]) and d_new < d_old - 0.02 * L:
                            if skin is None:
                                skin = _Skin(arm, meshes)
                            if skin.overlap(n, tb):
                                ln = max(1e-6, bones[n].length)
                                gap = max(0.0, thr - d_new) + 0.2 * radii[n]
                                need = math.degrees(math.asin(min(1.0, gap / ln))) + 5.0
                                problems.append({"reason": "limb_into_body", "seconds": round(t, 4), "joint": joint,
                                                 "bone": n, "body_bone": tb, "out_needed_deg": round(need, 1),
                                                 "now": {f"{joint}.out": round(now_vals.get(joint, {}).get("out", 0.0), 2)}})
                # the skin into the scene's objects (schema 1.22): measured here, compared with the animation underneath below
                into_now = objects.into(t, cskin.points(), OBJ_TOL * L * wscale) if objects is not None else {}
                # a bone turning faster than a frame can show (relative to its parent)
                for j in joints:
                    for b in j["bones"]:
                        pb = pbs[b]
                        par = body.parent(b)
                        loc_q = (_pose_q(pbs[par].matrix).inverted() @ _pose_q(pb.matrix)) if par else _pose_q(pb.matrix)
                        if b in prev_local and prev_t is not None:
                            frames = max(1e-6, (t - prev_t) * rate)
                            dq = prev_local[b].rotation_difference(loc_q).angle
                            deg = math.degrees(min(dq, 2 * math.pi - dq)) / max(1.0, frames)
                            if deg > MAX_STEP_DEG:
                                problems.append({"reason": "too_fast", "seconds": round(t, 4), "joint": j["name"],
                                                 "bone": b, "deg_per_frame": round(deg, 1)})
                        prev_local[b] = loc_q
                prev_t = t
            finally:
                for b, m in kept.items():
                    pbs[b].matrix_basis = m
                for con in held_on:
                    con.mute = False
                bpy.context.view_layer.update()
            if into_now:  # only what this pose adds: the animation underneath may already touch something
                base_into = objects.into(t, cskin.points(), OBJ_TOL * L * wscale)
                for name, (depth, bone) in into_now.items():
                    if depth > base_into.get(name, (0.0, None))[0] + OBJ_TOL * L * wscale:
                        problems.append({"reason": "body_into_object", "seconds": round(t, 4), "object": name,
                                         "bone": bone, "depth_leg": round(depth / wscale / L, 4)})
    finally:
        for con in muted:
            con.mute = False
        scene.frame_set(saved)
    # one problem per (reason, joint/foot) and stretch: the worst of each run
    seen: dict[tuple, dict[str, Any]] = {}
    for p in problems:
        key = (p["reason"], p.get("joint") or p.get("foot") or p.get("object") or p.get("seat") or "",
               p.get("bone", "") if p["reason"] != "body_into_object" else "")
        cur = seen.get(key)
        score = p.get("deg_per_frame") or p.get("depth_leg") or abs(p.get("gap_leg") or 0) or p.get("off_by_leg") or p.get("short_by_leg") or p.get("out_needed_deg") or 1
        if cur is None or score > cur["_s"]:
            seen[key] = dict(p, _s=score)
    problems = [{k: v for k, v in p.items() if k != "_s"} for p in seen.values()]
    report = {"max_error_deg": round(max(errs, default=0.0), 4), "measured_on": "evaluated_pose", "samples": len(times),
              "legs_mode": {s: ("ik_target" if s in body.effector else body.leg_mode.get(s, "solved")) for s in legs},
              "max_contact_slip_leg": round(max(slips, default=0.0), 5),
              "lowest_foot_above_ground_leg": round(min(ground_min, default=0.0), 4),
              "worst_support_offset_leg": round(max(support_worst, default=0.0), 4),
              "max_ik_ankle_error_leg": round(max(knee_err, default=0.0), 4),
              "max_ik_knee_offset_leg": round(max(knee_off, default=0.0), 4),
              "kept_feet": sorted(kept_feet),
              **({"seats": {n: {"worst_gap_leg": round(v["worst_gap"], 5),
                                "resting_on": sorted(v["on"], key=lambda k: -v["on"][k]),
                                "hips_moved_leg": [round(x, 4) for x in v["hips_moved_leg"]]}
                            for n, v in seat_report.items()}} if seats else {}),
              "objects_checked": len(objects.objs) if objects is not None else 0,
              "body_check": "capsules, then the deformed mesh" if radii else "off"}
    return {"chain": write, "rotation_modes": {b: pbs[b].rotation_mode for b in write}, "deltas": deltas,
            "locations": locations, "located": sorted(located), "report": report, "problems": problems}


NEAR = 0.15  # leg lengths: parts closer than this to an object are reported in contacts
OBJECTS_WITHIN = 1.0  # leg lengths from the skin: objects reported in objects


class _Geometry:
    """Raw readouts for read_joints (schema 1.22), in the character's frame (forward, left, up from the armature's
    origin) and in leg lengths: the joints as points (a stick figure), the parts near scene objects with their gap,
    the objects' boxes. No interpretation: the agent compares them."""

    def __init__(self, arm, body: Body, request: dict[str, Any]) -> None:
        from .aim_solver import _deforming_meshes
        from .seat import SceneObjects, Skin
        self.arm, self.body = arm, body
        mw = arm.matrix_world
        self.scale = mw.to_scale()[0] or 1.0
        self.unit = body.leg_len * self.scale
        self.origin = mw.translation.copy()
        f = (mw.to_3x3() @ body.fwd)
        up = Vector((0.0, 0.0, 1.0))
        f = (f - up * f.dot(up)).normalized()
        self.axes = (f, up.cross(f), up)
        table = request.get("table") or body.joints
        self.joints = body.joints
        bone_joint = {b: j["name"] for j in table for b in j["bones"]}
        meshes = _deforming_meshes(arm)
        self.skin = Skin(meshes) if meshes else None
        self.objects = SceneObjects(request["character_id"], meshes, self.skin.names if self.skin else None) if meshes else None
        self.part_of: list[str | None] = []
        if self.skin is not None:
            for name in self.skin.names:
                b = arm.data.bones.get(name) if name else None
                while b is not None and b.name not in bone_joint:
                    b = b.parent
                self.part_of.append(bone_joint[b.name] if b is not None else None)
        # schema 1.23: the two hands' skins (vertex positions in Skin.points() order, the faces of each hand)
        self.hands: dict[str, tuple[Any, list[list[int]]]] = {}
        hand_joints = {j["name"] for j in self.joints if j["type"] == "hand"}
        if self.skin is not None and len(hand_joints) == 2:
            import numpy as np
            part_ids = {pj: {i for i, p in enumerate(self.part_of) if p == pj} for pj in hand_joints}
            base = 0
            per: dict[str, tuple[list[int], list[list[int]]]] = {pj: ([], []) for pj in hand_joints}
            for mo in meshes:
                grp = self.skin.groups[mo.name]
                for pj in hand_joints:
                    mine = np.nonzero(np.isin(grp, list(part_ids[pj])))[0]
                    if not len(mine):
                        continue
                    idx, faces = per[pj]
                    remap = {int(v): len(idx) + j for j, v in enumerate(mine)}
                    idx.extend(base + int(v) for v in mine)
                    faces.extend([remap[v] for v in p.vertices] for p in mo.data.polygons
                                 if all(v in remap for v in p.vertices))
                base += len(grp)
            self.hands = {pj: (np.array(idx, dtype=np.int64), faces) for pj, (idx, faces) in per.items() if faces}

    def hand_contact(self, skin_pts) -> list[dict[str, Any]]:
        """The gap between the two hands (schema 1.23): the nearest point of one hand to the other hand's skin
        (negative: that deep inside it, by the 3-ray vote). Only when they are within NEAR."""
        from mathutils.bvhtree import BVHTree
        from .meshgeom import is_inside
        if len(self.hands) != 2:
            return []
        co = skin_pts[0]
        (pa, (ia, _fa)), (pb, (ib, fb)) = sorted(self.hands.items())
        if max(ia.max(), ib.max()) >= len(co):
            return []
        bvh = BVHTree.FromPolygons([Vector(c) for c in co[ib].tolist()], fb)
        near = NEAR * self.unit
        best = None
        for c in co[ia].tolist():
            p = Vector(c)
            loc, _n, _i, d = bvh.find_nearest(p, near)
            if loc is None:
                continue
            gap = -d if (d > 0.002 * self.unit and is_inside(bvh, p)) else d
            if best is None or gap < best[0]:
                best = (gap, p)
        if best is None:
            return []
        return [{"part": pa, "body_part": pb, "gap": round(best[0] / self.unit, 4), "at": self.local(best[1])}]

    def local(self, w: Vector) -> list[float]:
        d = w - self.origin
        return [round(d.dot(a) / self.unit, 3) for a in self.axes]

    def at(self, t: float, pts: bool, con: bool, obj: bool) -> dict[str, Any]:
        from .seat import near_parts, object_boxes
        arm, pbs, mw = self.arm, self.arm.pose.bones, self.arm.matrix_world
        out: dict[str, Any] = {}
        if pts:
            p: dict[str, list[float]] = {}
            for j in self.joints:
                first, last = j["bones"][0], j["bones"][-1]
                p[j["name"]] = self.local(mw @ pbs[first].head)
                if j["type"] == "hand" or j["name"] == "head":
                    p[j["name"] + "_end"] = self.local(mw @ pbs[last].tail)
                if j["type"] == "foot":
                    p["toes_" + j["side"]] = self.local(mw @ limb.toe_position(arm, limb.toe_point(arm, first)))
            out["points"] = p
        if (con or obj) and self.skin is not None and self.objects is not None:
            skin_pts = self.skin.points()
            if con:
                out["contacts"] = [{"part": c["part"], "object": c["object"], "gap": round(c["gap"] / self.unit, 4),
                                    "at": self.local(c["at"])}
                                   for c in near_parts(self.objects, t, skin_pts, self.part_of, NEAR * self.unit,
                                                       0.002 * self.unit)] + self.hand_contact(skin_pts)
            if obj:
                boxes = {}
                for name, corners in object_boxes(self.objects, t, skin_pts, OBJECTS_WITHIN * self.unit):
                    loc = [self.local(c) for c in corners]
                    boxes[name] = {"min": [min(v[i] for v in loc) for i in range(3)],
                                   "max": [max(v[i] for v in loc) for i in range(3)]}
                out["objects"] = boxes
        elif con or obj:
            out.update({k: ([] if k == "contacts" else {}) for k, w in (("contacts", con), ("objects", obj)) if w})
        return out


def read(request: dict[str, Any]) -> dict[str, Any]:
    """Slider values of the joints at times, as the viewer sees them (every layer on)."""
    arm = armature_object(request["character_id"])
    scene = bpy.context.scene
    bones, pbs = arm.data.bones, arm.pose.bones
    body = Body(arm, request)
    L = body.leg_len
    saved = scene.frame_current
    out = []
    want_pts, want_con, want_obj = (bool(request.get(k)) for k in ("points", "contacts", "objects"))
    geo = _Geometry(arm, body, request) if (want_pts or want_con or want_obj) else None
    try:
        for t in request["times"]:
            _frame(scene, t)
            B = {pb.name: pb.matrix.copy() for pb in pbs}
            row: dict[str, dict[str, float]] = {}
            for j in body.joints:
                vals, off = _sliders_of(body, bones, B, j)
                row[j["name"]] = {a: round(v, 4 if a.startswith("shift") else 2) for a, v in vals.items()}
                if off > 2.0:
                    row[j["name"]]["off_axis_deg"] = round(off, 1)
            key = {"seconds": round(t, 6), "joints": row}
            if geo is not None:
                key.update(geo.at(t, want_pts, want_con, want_obj))
            out.append(key)
    finally:
        scene.frame_set(saved)
    return {"keys": out, "leg_length": round(L, 5),
            "legs_mode": {s: ("ik_target" if s in body.effector else body.leg_mode.get(s, "solved")) for s in body.legs}}
