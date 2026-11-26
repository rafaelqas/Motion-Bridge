"""grasp_object solver (schema 1.2): where the object sits in the hand, the arm pose, the finger contacts.

Everything is measured on the real meshes:

* the character's deforming mesh is skinned (linear blend) from MotionBridge finger rotations and
  expressed in the hand bone's frame, so one set of finger sweeps serves every candidate placement;
* the object is a BVH in its own local space, scaled to armature units;
* a candidate puts a thin part of the object (thickness below the hand aperture) between the thumb and
  the index pinch point, with the object's bulk pointing away from the palm; the palm must stay outside,
  the index and the thumb must touch opposite faces, and the arm must reach it;
* each finger closes until it touches the surface or would cross it between two steps (thin shells such
  as a hat brim are crossed, not entered, so crossing is tested with rays between steps);
* the arm is solved analytically (two bones + wrist) in the plane of the current elbow;
* the winner is applied for a moment and checked on the evaluated (deformed) mesh, then the pose is restored.

Over an animated scene the solver works at the grasp frame with everything as animated there (body, arm,
the object), except two things: MotionBridge's own arm layers and object holds are muted while it solves,
and an object whose own animation hands it off at the grasp frame is read one frame earlier (where the hand
must meet it; see ``attach.plan``).
"""

from __future__ import annotations

import math
import os
import time
from typing import Any, Callable, Sequence

import bpy
from mathutils import Euler, Matrix, Quaternion, Vector
from mathutils.bvhtree import BVHTree

from ..vendor_core.motionbridge_core.errors import MBError
from .rig_inspector import armature_object

CURL_STEPS = [i / 20 for i in range(21)]
OPPOSITIONS = (0.25, 0.5, 0.75, 1.0)
COARSE_VERTS = 60
PALM_VERTS = 300
MAX_SITES = 80
MAX_EVALUATED = 150
SUPPORT_CURL = 0.35  # fingers that find nothing to touch rest loosely closed


def _quat(values: Sequence[float], mode: str) -> Quaternion:
    if mode == "QUATERNION":
        return Quaternion(values).normalized()
    if mode == "AXIS_ANGLE":
        return Quaternion(Vector(values[1:4]), values[0])
    return Euler(values, mode).to_quaternion()


def _values(q: Quaternion, mode: str, current: Sequence[float]) -> list[float]:
    if mode == "QUATERNION":
        return list(q if q.dot(Quaternion(current)) >= 0 else -q)
    if mode == "AXIS_ANGLE":
        axis, angle = q.to_axis_angle()
        return [angle, axis.x, axis.y, axis.z]
    return list(q.to_euler(mode, Euler(current[:3], mode)))


def _basis(pb: bpy.types.PoseBone, q: Quaternion) -> Matrix:
    return Matrix.Translation(pb.location) @ q.to_matrix().to_4x4() @ Matrix.Diagonal((*pb.scale, 1.0))


def _subsample(ids: list[int], n: int) -> list[int]:
    if len(ids) <= n:
        return list(ids)
    step = len(ids) / n
    return [ids[int(k * step)] for k in range(n)]


def _frame(x: Vector, y_hint: Vector) -> Matrix:
    x = x.normalized()
    y = (y_hint - x * y_hint.dot(x)).normalized()
    return Matrix((x, y, x.cross(y))).transposed()


class HandModel:
    """Skinned finger and palm vertices of one hand, in the hand bone's frame (armature units)."""

    def __init__(self, arm: bpy.types.Object, hand_bone: str, fingers: dict[str, list[str]],
                 finger_pose: Callable[[dict[str, float], float], dict[str, list[float]]]) -> None:
        self.arm, self.hand, self.fingers, self.finger_pose = arm, hand_bone, fingers, finger_pose
        bones = arm.data.bones
        self.rest = {b.name: b.matrix_local.copy() for b in bones}
        self.rest_inv = {n: m.inverted() for n, m in self.rest.items()}
        self.pose = {pb.name: pb.matrix.copy() for pb in arm.pose.bones}
        self.hand_inv = self.pose[hand_bone].inverted()
        self.finger_bones = [b for js in fingers.values() for b in js]
        self.order = sorted(self.finger_bones, key=lambda n: len(bones[n].parent_recursive))
        self.modes = {n: arm.pose.bones[n].rotation_mode for n in self.finger_bones}
        self.verts: dict[str, list[tuple[Vector, list[tuple[str, float]]]]] = {f: [] for f in fingers}
        palm: list[tuple[Vector, list[tuple[str, float]]]] = []
        deform = {b.name for b in bones if b.use_deform}
        owner = {b: f for f, js in fingers.items() for b in js}
        self.meshes = [o for o in bpy.context.scene.objects if o.type == "MESH" and any(
            m.type == "ARMATURE" and m.object == arm for m in o.modifiers)]
        self.mesh_ids: dict[str, list[tuple[bpy.types.Object, int]]] = {f: [] for f in fingers}
        for mesh in self.meshes:
            groups = {g.index: g.name for g in mesh.vertex_groups}
            if not any(g in owner for g in groups.values()):
                continue
            to_arm = arm.matrix_world.inverted() @ mesh.matrix_world
            for v in mesh.data.vertices:
                ws = [(groups[g.group], g.weight) for g in v.groups if g.weight > 1e-4 and groups.get(g.group) in deform]
                if not ws:
                    continue
                total = sum(w for _n, w in ws)
                ws = [(n, w / total) for n, w in ws]
                dom, dw = max(ws, key=lambda x: x[1])
                if dom in owner and dw > 0.5:
                    self.verts[owner[dom]].append((to_arm @ v.co, ws))
                    self.mesh_ids[owner[dom]].append((mesh, v.index))
                elif dom == hand_bone and dw > 0.6:
                    palm.append((to_arm @ v.co, ws))
        missing = [f for f, vs in self.verts.items() if not vs]
        if missing:
            raise MBError("UNSUPPORTED_RIG", f"No mesh vertices are weighted to the finger(s) {', '.join(missing)}.",
                          {"fingers": missing, "reason": "no_skinned_vertices",
                           "action": "the finger bones must deform a mesh (Armature modifier + vertex groups)"})
        self.coarse = {f: _subsample(list(range(len(vs))), COARSE_VERTS) for f, vs in self.verts.items()}
        self.palm = self.skin(_subsample(palm, PALM_VERTS), {}) if palm else []

    def rotations(self, curls: dict[str, float], opposition: float) -> dict[str, Quaternion]:
        return {b: _quat(v, self.modes[b]) for b, v in self.finger_pose(curls, opposition).items()}

    def fk(self, rotations: dict[str, Quaternion]) -> dict[str, Matrix]:
        bones = self.arm.data.bones
        pm: dict[str, Matrix] = {}
        for name in self.order:
            parent = bones[name].parent.name
            ppose = pm.get(parent, self.pose[parent])
            pb = self.arm.pose.bones[name]
            q = rotations.get(name, pb.rotation_quaternion if pb.rotation_mode == "QUATERNION" else
                              _quat(list(pb.rotation_euler), pb.rotation_mode))
            pm[name] = ppose @ (self.rest_inv[parent] @ self.rest[name]) @ _basis(pb, q)
        return pm

    def skin(self, items: Sequence[tuple[Vector, list[tuple[str, float]]]], pm: dict[str, Matrix]) -> list[Vector]:
        out = []
        for co, ws in items:
            acc = Vector()
            for n, w in ws:
                acc += w * ((pm[n] if n in pm else self.pose[n]) @ (self.rest_inv[n] @ co))
            out.append(self.hand_inv @ acc)
        return out

    def finger_points(self, finger: str, pm: dict[str, Matrix], coarse: bool) -> list[Vector]:
        items = self.verts[finger]
        if coarse:
            items = [items[i] for i in self.coarse[finger]]
        return self.skin(items, pm)

    def tip(self, finger: str, pm: dict[str, Matrix]) -> Vector:
        last = self.fingers[finger][-1]
        return self.hand_inv @ (pm[last] @ Vector((0.0, self.arm.data.bones[last].length, 0.0)))


class ObjectShape:
    """The object as a BVH in its local space, scaled to the armature's units."""

    def __init__(self, arm: bpy.types.Object, obj: bpy.types.Object, world: Matrix | None = None) -> None:
        depsgraph = bpy.context.evaluated_depsgraph_get()
        evaluated = obj.evaluated_get(depsgraph)
        mesh = evaluated.to_mesh()
        try:
            full = arm.matrix_world.inverted() @ (world if world is not None else evaluated.matrix_world)
            self.scale = full.to_scale()[0]
            self.to_arm = full @ Matrix.Scale(1.0 / self.scale, 4)  # rigid: scaled local -> armature
            verts = [v.co * self.scale for v in mesh.vertices]
            self.bvh = BVHTree.FromPolygons(verts, [p.vertices[:] for p in mesh.polygons])
            # Surface samples: every face centre, plus points toward the corners of large faces (a disc's
            # cap is one face whose centre is far from its graspable rim).
            self.faces = []
            for poly in mesh.polygons:
                center = poly.center * self.scale
                self.faces.append((center, poly.normal.copy()))
                if len(poly.vertices) > 4:
                    for vi in poly.vertices:
                        self.faces.append((center + (verts[vi] - center) * 0.92, poly.normal.copy()))
            self.centroid = sum(verts, Vector()) / max(len(verts), 1)
        finally:
            evaluated.to_mesh_clear()
        if not self.faces:
            raise MBError("INVALID_PARAMETER", f"Object {obj.name!r} has no faces to hold.", {"object": obj.name})

    def nearest(self, p: Vector) -> tuple[float, Vector | None]:
        loc, normal, _i, dist = self.bvh.find_nearest(p)
        return (dist, normal) if loc is not None else (1e9, None)

    def crossed(self, a: Vector, b: Vector) -> bool:
        seg = b - a
        length = seg.length
        return length > 1e-9 and self.bvh.ray_cast(a, seg / length, length)[0] is not None


class BodyShape:
    """The character's own deformed mesh at the grasp time, minus the grasping arm (armature space).

    A grasp must not put a finger or the palm into the head or the chest (for example a thumb inside a hat
    that is still on the head)."""

    def __init__(self, arm: bpy.types.Object, model: HandModel, arm_root: str) -> None:
        subtree = {arm_root} | {b.name for b in arm.data.bones[arm_root].children_recursive}
        depsgraph = bpy.context.evaluated_depsgraph_get()
        to_arm = arm.matrix_world.inverted()
        verts: list[Vector] = []
        polys: list[tuple[int, ...]] = []
        for mesh in model.meshes:
            groups = {g.index: g.name for g in mesh.vertex_groups}
            keep = []
            for v in mesh.data.vertices:
                ws = [(groups.get(g.group), g.weight) for g in v.groups if g.weight > 1e-4]
                dom = max(ws, key=lambda x: x[1])[0] if ws else None
                keep.append(dom not in subtree)
            ev = mesh.evaluated_get(depsgraph)
            me = ev.to_mesh()
            try:
                if len(me.vertices) != len(keep):
                    continue
                base = len(verts)
                m = to_arm @ ev.matrix_world
                verts.extend(m @ v.co for v in me.vertices)
                polys.extend(tuple(base + i for i in p.vertices) for p in me.polygons if all(keep[i] for i in p.vertices))
            finally:
                ev.to_mesh_clear()
        self.bvh = BVHTree.FromPolygons(verts, polys) if polys else None

    def nearest(self, p: Vector) -> tuple[float, Vector | None]:
        if self.bvh is None:
            return 1e9, None
        loc, normal, _i, dist = self.bvh.find_nearest(p)
        return (dist, normal) if loc is not None else (1e9, None)

    def crossed(self, a: Vector, b: Vector) -> bool:
        if self.bvh is None:
            return False
        seg = b - a
        length = seg.length
        return length > 1e-9 and self.bvh.ray_cast(a, seg / length, length)[0] is not None


def _hits_body(body: BodyShape, to_arm: Matrix, sweep: list[list[Vector]], upto: int, eps: float) -> bool:
    """A finger touches or crosses the body somewhere between open and its contact step."""
    previous = None
    for points in sweep[:upto + 1]:
        mapped = [to_arm @ p for p in points]
        if any(body.nearest(p)[0] < eps for p in mapped[::2]):
            return True
        if previous is not None and any(body.crossed(a, b) for a, b in zip(previous[::2], mapped[::2])):
            return True
        previous = mapped
    return False


def _first_contact(shape: ObjectShape, inv: Matrix, sweep: list[list[Vector]], eps: float) -> dict[str, Any] | None:
    previous = None
    for step, points in enumerate(sweep):
        local = [inv @ p for p in points]
        best, normal, where = 1e9, None, None
        for p in local:
            d, n = shape.nearest(p)
            if d < best:
                best, normal, where = d, n, p
        if step == 0 and best <= eps:
            return {"step": 0, "start_inside": True}
        crossed = previous is not None and any(shape.crossed(a, b) for a, b in zip(previous, local))
        if crossed or best <= eps:
            return {"step": step, "crossed": crossed, "distance": best, "normal": normal, "point": where}
        previous = local
    return None


def _arm_path_hits_body(arm: bpy.types.Object, chain: list[str], arm_q: dict[str, Quaternion], body: "BodyShape",
                        steps: tuple[float, ...] = (0.25, 0.5, 0.75, 1.0),
                        from_q: dict[str, Quaternion] | None = None) -> float | None:
    """Where on its way from the pose it has now to the grasp the arm (the upper arm past the shoulder joint and the
    forearm, as bone lines) crosses the body (a robot's shoulder bar, the head under a hat), as 0..1; None: clear.
    The layer interpolates each bone's rotation, as here (schema 1.18)."""
    pbs = arm.pose.bones
    saved = {n: pbs[n].matrix_basis.copy() for n in chain}

    def segments() -> list[tuple[Vector, Vector]]:
        sh, el, wr = (pbs[n].head.copy() for n in chain)
        return [(sh.lerp(el, 0.3), el), (el, wr)]

    try:
        # what the arm already crosses as animated (a robot's upper arm runs inside its shoulder pistons) is its own
        own = [body.crossed(a, b) for a, b in segments()]
        start = dict(from_q) if from_q is not None else {n: saved[n].to_quaternion() for n in chain}
        for u in steps:
            for n in chain:
                loc, _r, scl = saved[n].decompose()
                q = start[n].slerp(arm_q[n], u) if start[n].dot(arm_q[n]) >= 0 else start[n].slerp(-arm_q[n], u)
                pbs[n].matrix_basis = Matrix.LocRotScale(loc, q, scl)
            bpy.context.view_layer.update()
            for idx, ((a, b), mine) in enumerate(zip(segments(), own)):
                if not mine and body.crossed(a, b):
                    if os.environ.get("MB_TRACE_GRASP"):
                        print("GRASPDBG seg", idx, "u", u, "own", own, "a", [round(x, 2) for x in a], "b", [round(x, 2) for x in b])
                    return u
        return None
    finally:
        for n, m in saved.items():
            pbs[n].matrix_basis = m
        bpy.context.view_layer.update()


def _waypoint(arm: bpy.types.Object, model: "HandModel", chain: list[str], target: Matrix,
              arm_q: dict[str, Quaternion], body: "BodyShape") -> dict[str, Quaternion] | None:
    """A pose halfway that takes the arm around the body when the straight way (each bone's rotation interpolated)
    goes through it: the hand halfway in direction and turn, pushed out from the chest (then also up), as far as it
    takes for both halves of the way to be clear (schema 1.18). None: no such pose."""
    upper, lower, hand = chain
    pbs = arm.pose.bones
    sh = pbs[upper].head.copy()
    p0, p1 = pbs[hand].head.copy(), target.translation.copy()
    reach = (model.rest[lower].translation - model.rest[upper].translation).length + \
        (model.rest[hand].translation - model.rest[lower].translation).length
    d0, d1 = (p0 - sh), (p1 - sh)
    if d0.length < 1e-9 or d1.length < 1e-9:
        return None
    mid = d0.normalized().slerp(d1.normalized(), 0.5, d0.normalized().orthogonal())
    clav = pbs[upper].parent
    chest = clav.parent if clav is not None and clav.parent is not None else clav
    out = (sh - chest.head) if chest is not None else mid.orthogonal()
    up = (pbs[upper].head - (chest.head if chest is not None else sh))
    out = out.normalized() if out.length > 1e-9 else mid.orthogonal().normalized()
    q0 = (arm.pose.bones[hand].matrix).to_quaternion()
    qm = q0.slerp(target.to_quaternion(), 0.5)
    _l, _r, scl = target.decompose()
    for extra in (Vector(), up.normalized() * 0.4 if up.length > 1e-9 else Vector()):
        for k in (0.3, 0.6, 1.0):
            d = (mid * (0.5 * (d0.length + d1.length)) + (out + extra) * (k * reach))
            pos = sh + d.normalized() * min(d.length, 0.95 * reach)
            q_wp = _two_bone(arm, model, chain, Matrix.LocRotScale(pos, qm, scl))
            if (_arm_path_hits_body(arm, chain, q_wp, body) is None
                    and _arm_path_hits_body(arm, chain, arm_q, body, from_q=q_wp) is None):
                return q_wp
    return None


def _two_bone(arm: bpy.types.Object, model: HandModel, chain: list[str], target: Matrix,
              pole_hint: Vector | None = None) -> dict[str, Quaternion]:
    """Basis rotations of upper/lower/hand putting the hand bone matrix at ``target`` (armature space).

    ``pole_hint`` (armature space, a length) biases the bend direction: with a nearly straight limb the current
    elbow/knee says little about where it bends, and the solution would flip between frames."""
    upper, lower, hand = chain
    rest, pose = model.rest, model.pose
    pbs = arm.pose.bones
    a_len = (rest[lower].translation - rest[upper].translation).length
    b_len = (rest[hand].translation - rest[lower].translation).length
    shoulder = pose[upper].translation
    goal = target.translation
    dist = min((goal - shoulder).length, 0.999 * (a_len + b_len))
    axis = (goal - shoulder).normalized()
    cos_a = (a_len ** 2 + dist ** 2 - b_len ** 2) / (2 * a_len * dist)
    angle = math.acos(max(-1.0, min(1.0, cos_a)))
    pole = pose[lower].translation - shoulder
    if pole_hint is not None:
        pole = pole - axis * pole.dot(axis) + pole_hint
    pole = pole - axis * pole.dot(axis)
    pole = pole.normalized() if pole.length > 1e-6 else axis.orthogonal().normalized()
    elbow = shoulder + axis * (a_len * math.cos(angle)) + pole * (a_len * math.sin(angle))

    def cur_q(name: str) -> Quaternion:
        pb = pbs[name]
        # normalized: animators' quaternions are often not unit (Blender normalizes them when it evaluates the pose)
        return pb.rotation_quaternion.normalized() if pb.rotation_mode == "QUATERNION" else _quat(
            list(pb.rotation_axis_angle) if pb.rotation_mode == "AXIS_ANGLE" else list(pb.rotation_euler), pb.rotation_mode)

    parent = arm.data.bones[upper].parent
    parent_pose = pose[parent.name] if parent else Matrix.Identity(4)
    parent_rest_inv = model.rest_inv[parent.name] if parent else Matrix.Identity(4)
    rest_u = parent_pose @ (parent_rest_inv @ rest[upper])
    cur_u = rest_u.to_3x3() @ cur_q(upper).to_matrix()
    swing = (pose[lower].translation - shoulder).rotation_difference(elbow - shoulder)
    new_u = swing.to_matrix() @ cur_u
    q_u = (rest_u.to_3x3().inverted() @ new_u).to_quaternion()
    pose_u = Matrix.Translation(rest_u.translation) @ new_u.to_4x4()
    rest_l = pose_u @ (model.rest_inv[upper] @ rest[lower])
    cur_l = rest_l.to_3x3() @ cur_q(lower).to_matrix()
    offset = (model.rest_inv[lower] @ rest[hand]).translation
    swing_l = (cur_l @ offset).rotation_difference(goal - elbow)
    new_l = swing_l.to_matrix() @ cur_l
    q_l = (rest_l.to_3x3().inverted() @ new_l).to_quaternion()
    pose_l = Matrix.Translation(rest_l.translation) @ new_l.to_4x4()
    rest_h = pose_l @ (model.rest_inv[lower] @ rest[hand])
    q_h = (rest_h.to_3x3().inverted() @ target.to_3x3().normalized()).to_quaternion()
    return {upper: q_u, lower: q_l, hand: q_h}


def solve(request: dict[str, Any]) -> dict[str, Any]:
    started = time.time()
    arm = armature_object(request["character_id"])
    obj = bpy.data.objects.get(request["object"])
    if obj is None or obj.type != "MESH":
        meshes = sorted(o.name for o in bpy.context.scene.objects if o.type == "MESH")[:50]
        raise MBError("INVALID_PARAMETER", f"No mesh object named {request['object']!r}.",
                      {"field": "payload.object", "reason": "object_not_found", "available": meshes})
    scene = bpy.context.scene
    saved_frame = scene.frame_current
    frame = scene.frame_start + float(request["seconds"]) * scene.render.fps / scene.render.fps_base
    hand_bone = request["hand_bone"]
    bones = arm.data.bones
    lower = bones[hand_bone].parent
    upper = lower.parent if lower is not None else None
    if lower is None or upper is None:
        raise MBError("UNSUPPORTED_RIG", f"{hand_bone!r} needs a forearm and an upper arm above it.",
                      {"bone": hand_bone, "reason": "no_arm_chain"})
    chain = [upper.name, lower.name, hand_bone]
    from . import attach as attach_mod
    from . import reach_layer

    muted_layers = reach_layer.set_muted(arm, True)
    attach_mod.set_muted(request["character_id"], True)
    try:
        since = None
        if request.get("reach_start_seconds") is not None:
            since = scene.frame_start + float(request["reach_start_seconds"]) * scene.render.fps / scene.render.fps_base
        attach_plan = attach_mod.plan(obj, frame, since) if request.get("attach", True) else {"mode": "parent"}
        if attach_plan.get("handoff_frame") is not None:
            hf = attach_plan["handoff_frame"]
            t_h = round((hf - scene.frame_start) * scene.render.fps_base / scene.render.fps, 6)
            prob = {"field": "payload.grasp_seconds", "reason": "object_handed_off_early",
                    "message": f"The object's own animation hands it over at frame {hf:g}, before the fingers arrive: "
                               "from there it would follow the hand with a stale offset (it would teleport).",
                    "handoff_seconds": t_h, "grasp_seconds": request["seconds"],
                    "action": "grasp when the object's own animation hands it over (or remove that hand-off)",
                    "fixes": [{"set": {"grasp_seconds": t_h},
                               "why": "the fingers arrive when the object's own animation hands it over"}]}
            raise MBError("INVALID_PARAMETER", prob["message"], dict({k: v for k, v in prob.items() if k != "message"},
                                                                     problems=[prob]))
        world = None
        if attach_plan["mode"] == "overlay" and abs(attach_plan["reference_frame"] - frame) > 1e-6:
            ref = attach_plan["reference_frame"]
            scene.frame_set(int(math.floor(ref)), subframe=ref - math.floor(ref))
            world = obj.matrix_world.copy()
        scene.frame_set(int(math.floor(frame)), subframe=frame - math.floor(frame))
        result = _solve_at(request, arm, obj, chain, started, world)
        if request.get("attach", True):
            result["attach"] = attach_mod.plan_seconds(obj, frame)
        return result
    finally:
        attach_mod.set_muted(request["character_id"], False)
        if muted_layers:
            reach_layer.set_muted(arm, False)
        scene.frame_set(saved_frame)


def _solve_at(request: dict[str, Any], arm: bpy.types.Object, obj: bpy.types.Object, chain: list[str],
              started: float, world: Matrix | None = None) -> dict[str, Any]:
    fingers: dict[str, list[str]] = request["fingers"]
    longs = [f for f in fingers if f != "thumb"]
    pinch_finger = "index" if "index" in fingers else longs[0]
    model = HandModel(arm, request["hand_bone"], fingers, request["finger_pose"])
    shape = ObjectShape(arm, obj, world)
    bones = arm.data.bones
    finger_len = sum(bones[b].length for b in fingers[pinch_finger])
    eps = 0.012 * finger_len

    # finger sweeps (coarse vertices, hand frame): long fingers once, the thumb for each opposition
    sweeps: dict[tuple[str, float | None], list[list[Vector]]] = {}
    for opp in OPPOSITIONS:
        for curl in CURL_STEPS:
            pm = model.fk(model.rotations({f: curl for f in fingers}, opp))
            for f in fingers:
                if f == "thumb":
                    sweeps.setdefault(("thumb", opp), []).append(model.finger_points(f, pm, True))
                elif opp == OPPOSITIONS[0]:
                    sweeps.setdefault((f, None), []).append(model.finger_points(f, pm, True))

    contact = request.get("contacts", {}).get("thumb_index", {})
    opp_c = float(contact.get("opposition", 0.7))
    pm_closed = model.fk(model.rotations({"thumb": float(contact.get("thumb_curl", 0.5)),
                                          pinch_finger: float(contact.get("index_curl", 0.5))}, opp_c))
    pm_open = model.fk(model.rotations({"thumb": 0.0, pinch_finger: 0.0}, opp_c))
    pinch = (model.tip("thumb", pm_closed) + model.tip(pinch_finger, pm_closed)) / 2
    # Closing axis: the direction in which the thumb and the pinch finger come together at the contact
    # (their relative velocity just before touching), not the line between the open tips.
    t_c, i_c = float(contact.get("thumb_curl", 0.5)), float(contact.get("index_curl", 0.5))
    pm_before = model.fk(model.rotations({"thumb": max(0.0, t_c - 0.2), pinch_finger: max(0.0, i_c - 0.2)}, opp_c))
    thumb_move = model.tip("thumb", pm_closed) - model.tip("thumb", pm_before)
    finger_move = model.tip(pinch_finger, pm_closed) - model.tip(pinch_finger, pm_before)
    closing = thumb_move - finger_move
    if closing.length < 1e-9:
        closing = model.tip(pinch_finger, pm_open) - model.tip("thumb", pm_open)
    closing = closing.normalized()
    aperture = (model.tip(pinch_finger, pm_open) - model.tip("thumb", pm_open)).length
    palm_center = sum(model.palm, Vector()) / len(model.palm) if model.palm else Vector()
    inward = palm_center - pinch
    inward = (inward - closing * inward.dot(closing)).normalized()

    # thin sites: faces whose opposite surface is closer than ~half the hand aperture
    sites = []
    for center, normal in shape.faces:
        hit = shape.bvh.ray_cast(center - normal * 1e-4, -normal, aperture)
        if hit[0] is not None:
            thickness = (hit[0] - center).length
            if thickness < 0.45 * aperture:
                sites.append((center, normal, thickness))
    if not sites:
        raise MBError("SOLVER_FAILED", f"{obj.name!r} has no part thin enough for a pinch with this hand.",
                      {"object": obj.name, "reason": "no_thin_part", "hand_aperture": round(aperture, 4)})
    # Prefer the outer rim (a hat's brim, a plate's edge): rank thin sites by distance from the object's
    # centre and keep the outer ones, spread around the rim.
    radius = {id(s): (s[0] - shape.centroid).length for s in sites}
    r_max = max(radius.values())
    sites.sort(key=lambda s: -radius[id(s)])
    outer = [s for s in sites if radius[id(s)] >= 0.75 * r_max] or sites
    stride = max(1, len(outer) // MAX_SITES)
    sites = outer[::stride][:MAX_SITES]
    rim = {id(s): radius[id(s)] / r_max for s in sites}

    hand_now = model.pose[request["hand_bone"]]
    fwd = None
    if request.get("forward"):  # the character's front (armature space), flat
        up_ = (arm.matrix_world.inverted().to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized()
        f_ = Vector(request["forward"])
        f_ = f_ - up_ * f_.dot(up_)
        fwd = f_.normalized() if f_.length > 1e-9 else None
    shoulder = model.pose[chain[0]].translation
    reach_max = 0.995 * ((model.rest[chain[1]].translation - model.rest[chain[0]].translation).length +
                         (model.rest[chain[2]].translation - model.rest[chain[1]].translation).length)
    candidates, nearest_out = [], 1e9
    for site in sites:
        center, normal, thickness = site
        rim_score = rim[id(site)]
        middle = center - normal * (thickness / 2)
        bulk = shape.centroid - middle
        bulk = bulk - normal * bulk.dot(normal)
        if bulk.length < 1e-6:
            continue
        for sign in (1, -1):
            site_frame = _frame(normal * sign, bulk)
            for jitter in (-25.0, 0.0, 25.0):
                hand_frame = _frame(closing, -inward) @ Matrix.Rotation(math.radians(jitter), 3, "X")
                rot = (hand_frame @ site_frame.inverted()).to_4x4()
                for depth in (0.0, 0.12, 0.25, 0.4):
                    in_hand = Matrix.Translation(pinch + inward * (depth * finger_len)) @ rot @ Matrix.Translation(-middle)
                    target = shape.to_arm @ in_hand.inverted()
                    distance = (target.translation - shoulder).length
                    if distance > reach_max:
                        nearest_out = min(nearest_out, distance)
                        continue
                    turn = hand_now.to_quaternion().rotation_difference(target.to_quaternion()).angle
                    cost = turn + 1.5 * (1.0 - rim_score)
                    candidates.append((cost, in_hand, target, {"sign": sign, "jitter_deg": jitter, "depth": depth,
                                                               "rim": round(rim_score, 3), "turn_deg": round(math.degrees(turn), 1),
                                                               "_site": (middle.copy(), normal.copy())}))
    if not candidates and nearest_out >= 1e9:
        raise MBError("SOLVER_FAILED", f"{obj.name!r} offers no edge a pinch can hold (thin part with its bulk to one side).",
                      {"object": obj.name, "reason": "no_graspable_edge", "thin_sites": len(sites)})
    if not candidates:
        raise MBError("UNREACHABLE_TARGET", f"The {request['side']} hand cannot reach {obj.name!r} at this time.",
                      {"object": obj.name, "arm_length": round(reach_max, 4), "nearest_distance": round(nearest_out, 4),
                       "action": "move the character or the object closer, or choose another grasp_seconds"})
    candidates.sort(key=lambda c: c[0])

    body = BodyShape(arm, model, chain[0])
    valid = []
    rejected_body = 0
    why = {"palm_inside_object": 0, "palm_in_body": 0, "finger_starts_inside": 0, "finger_misses": 0,
           "thumb_misses_or_same_side": 0, "finger_or_thumb_in_body": 0}
    for cost, in_hand, target, info in candidates[:MAX_EVALUATED * 2]:
        site_mid, site_normal = info["_site"]
        if len(valid) >= 12:
            break
        inv = in_hand.inverted()
        if any(shape.nearest(inv @ p)[0] < eps for p in model.palm[::3]):
            why["palm_inside_object"] += 1
            continue
        if any(body.nearest(target @ p)[0] < eps for p in model.palm[::3]):
            rejected_body += 1
            why["palm_in_body"] += 1
            continue
        first = _first_contact(shape, inv, sweeps[(pinch_finger, None)], eps)
        if not first or first.get("start_inside") or first.get("normal") is None:
            why["finger_starts_inside" if first and first.get("start_inside") else "finger_misses"] += 1
            continue
        thumb = None
        for opp in OPPOSITIONS:
            hit = _first_contact(shape, inv, sweeps[("thumb", opp)], eps)
            if hit and not hit.get("start_inside") and hit.get("normal") is not None:
                # a pinch: the thumb and the pinch finger end on opposite sides of the held part
                if (hit["point"] - site_mid).dot(site_normal) * (first["point"] - site_mid).dot(site_normal) >= 0:
                    continue
                opposed = hit["normal"].dot(first["normal"])
                if opposed < -0.3 and (thumb is None or opposed < thumb[2] - 0.1 or
                                       (abs(opposed - thumb[2]) <= 0.1 and hit["step"] < thumb[1]["step"])):
                    thumb = (opp, hit, opposed)
        if thumb is None:
            why["thumb_misses_or_same_side"] += 1
            continue
        if (_hits_body(body, target, sweeps[(pinch_finger, None)], first["step"], eps)
                or _hits_body(body, target, sweeps[("thumb", thumb[0])], thumb[1]["step"], eps)):
            rejected_body += 1
            why["finger_or_thumb_in_body"] += 1
            continue
        others = {f: _first_contact(shape, inv, sweeps[(f, None)], eps) for f in longs if f != pinch_finger}
        others = {f: (hit if hit and not hit.get("start_inside")
                      and not _hits_body(body, target, sweeps[(f, None)], hit["step"], eps) else None)
                  for f, hit in others.items()}
        support = sum(1 for v in others.values() if v and not v.get("start_inside"))
        score = cost + 0.15 * (len(longs) - 1 - support) + 0.02 * first["step"] + 0.6 * (1 + thumb[2])
        if fwd is not None:  # schema 1.18: among the holds that work, a hand behind the shoulder (behind the head) last
            score += 2.0 * max(0.0, -(target.translation - shoulder).dot(fwd)) / reach_max
        valid.append((score, cost, in_hand, target, info, first, thumb, others))
    if not valid:
        raise MBError("SOLVER_FAILED", f"No placement lets the thumb and the {pinch_finger} hold {obj.name!r} from opposite sides.",
                      {"object": obj.name, "reason": "no_valid_grasp", "candidates": len(candidates),
                       "evaluated": min(len(candidates), MAX_EVALUATED * 2), "blocked_by_body": rejected_body,
                       "rejections": why, "hand_aperture": round(aperture, 4), "thin_sites": len(sites),
                       "action": "choose another grasp_seconds or bring a thin edge of the object nearer the hand"})
    valid.sort(key=lambda v: v[0])
    # the arm itself must get there without going through the body (schema 1.18): the best placement whose way is
    # clear (a brim behind the head is reached through the shoulder; the one in front is not)
    chosen, arm_q, blocked_arm, waypoint = None, None, [], None
    for cand in valid:
        q_ = _two_bone(arm, model, chain, cand[3])
        hit_u = _arm_path_hits_body(arm, chain, q_, body)
        if hit_u is None:
            chosen, arm_q = cand, q_
            break
        wp = _waypoint(arm, model, chain, cand[3], q_, body)  # around the body instead of through it
        if wp is not None:
            chosen, arm_q, waypoint = cand, q_, wp
            break
        blocked_arm.append(round(hit_u, 2))
    if chosen is None:
        raise MBError("SOLVER_FAILED", f"Every way to hold {obj.name!r} takes the arm through the body.",
                      {"object": obj.name, "reason": "arm_through_body", "valid_candidates": len(valid),
                       "blocked_at": blocked_arm[:12],
                       "action": "choose another grasp_seconds (the object elsewhere), or move the body first"})
    score, cost, in_hand, target, info, first, (opp, thumb_hit, opposed), others = chosen
    inv = in_hand.inverted()

    def refine(finger: str, step: int) -> float:
        lo, hi = CURL_STEPS[max(0, step - 1)], CURL_STEPS[step]
        base = [inv @ p for p in model.finger_points(finger, model.fk(model.rotations({finger: lo}, opp)), False)]
        for _ in range(7):
            mid = (lo + hi) / 2
            points = [inv @ p for p in model.finger_points(finger, model.fk(model.rotations({finger: mid}, opp)), False)]
            crossed = any(shape.crossed(a, b) for a, b in zip(base, points))
            if crossed or min(shape.nearest(p)[0] for p in points) <= eps * 0.5:
                hi = mid
            else:
                lo, base = mid, points
        return lo

    curls = {pinch_finger: refine(pinch_finger, first["step"]), "thumb": refine("thumb", thumb_hit["step"])}
    for f, hit in others.items():
        curls[f] = refine(f, hit["step"]) if hit and not hit.get("start_inside") else SUPPORT_CURL
    site = info.pop("_site")
    report = _verify(arm, obj, model, shape, chain, arm_q, curls, opp, eps, pinch_finger, site, world)
    report.update({
        "grip": request["grip"], "pinch_finger": pinch_finger, "opposition_normals_dot": round(opposed, 3),
        "hand_rotation_deg": info.get("turn_deg"), "placement": info,
        "candidates": len(candidates), "valid_candidates": len(valid), "blocked_by_body": rejected_body,
        "arm_blocked_by_body": len(blocked_arm), "elapsed_s": round(time.time() - started, 3),
        # which side of the body the hand takes it from (behind: the only hold that works there is behind the head)
        "hand_side": (None if fwd is None else ("behind" if (target.translation - shoulder).dot(fwd) < 0 else "front")),
    })
    pbs = arm.pose.bones

    def channels(qs: dict[str, Quaternion]) -> dict[str, Any]:
        out = {}
        for name, q in qs.items():
            pb = pbs[name]
            current = (list(pb.rotation_quaternion) if pb.rotation_mode == "QUATERNION" else
                       list(pb.rotation_axis_angle) if pb.rotation_mode == "AXIS_ANGLE" else list(pb.rotation_euler))
            out[name] = {"rotation_mode": pb.rotation_mode, "values": _values(q, pb.rotation_mode, current)}
        return out

    result = {"chain": chain, "arm": channels(arm_q), "fingers": {"curls": curls, "opposition": opp}, "report": report}
    if waypoint is not None:  # schema 1.18: the arm goes around the body, through this pose halfway (and back)
        result["waypoint"] = {"u": 0.5, "arm": channels(waypoint)}
        report["way_around_body"] = True
    return result


def _verify(arm, obj, model: HandModel, shape: ObjectShape, chain, arm_q, curls, opp, eps, pinch_finger,
            site: tuple[Vector, Vector], world: Matrix | None = None) -> dict[str, Any]:
    """Apply the solution for a moment and measure the evaluated (deformed) meshes against the object."""
    pbs = arm.pose.bones
    touched = list(chain) + model.finger_bones
    saved = {n: (pbs[n].rotation_mode, pbs[n].rotation_quaternion.copy(), pbs[n].rotation_euler.copy(),
                 tuple(pbs[n].rotation_axis_angle)) for n in touched}
    scale_world = arm.matrix_world.to_scale()[0]
    try:
        for name, q in list(arm_q.items()) + list(model.rotations(curls, opp).items()):
            pb = pbs[name]
            if pb.rotation_mode == "QUATERNION":
                pb.rotation_quaternion = q
            elif pb.rotation_mode == "AXIS_ANGLE":
                axis, angle = q.to_axis_angle()
                pb.rotation_axis_angle = (angle, *axis)
            else:
                pb.rotation_euler = q.to_euler(pb.rotation_mode, pb.rotation_euler)
        bpy.context.view_layer.update()
        depsgraph = bpy.context.evaluated_depsgraph_get()
        to_local = (world if world is not None else obj.matrix_world).inverted()
        contacts: dict[str, dict[str, Any]] = {}
        normals: dict[str, Vector] = {}
        points: dict[str, Vector] = {}
        evaluated_meshes = {}
        for finger, refs in model.mesh_ids.items():
            best, best_n = 1e9, None
            for mesh, index in refs:
                if mesh.name not in evaluated_meshes:
                    ev = mesh.evaluated_get(depsgraph)
                    evaluated_meshes[mesh.name] = (ev, ev.to_mesh(), ev.matrix_world.copy())
                _ev, me, mw = evaluated_meshes[mesh.name]
                if index >= len(me.vertices):
                    continue
                p = (to_local @ (mw @ me.vertices[index].co)) * shape.scale
                d, n = shape.nearest(p)
                if d < best:
                    best, best_n = d, n
                    points[finger] = p
            contacts[finger] = {"distance": round(best * scale_world, 5), "touching": best <= eps * 1.5}
            if best_n is not None:
                normals[finger] = best_n
        for ev, _me, _mw in evaluated_meshes.values():
            ev.to_mesh_clear()
        hand_world = arm.matrix_world @ pbs[chain[2]].matrix
    finally:
        for name, (mode, q, e, aa) in saved.items():
            pb = pbs[name]
            pb.rotation_mode = mode
            pb.rotation_quaternion, pb.rotation_euler, pb.rotation_axis_angle = q, e, aa
        bpy.context.view_layer.update()
    required = ["thumb", pinch_finger]
    opposed = (normals["thumb"].dot(normals[pinch_finger])
               if "thumb" in normals and pinch_finger in normals else None)
    # Which side of the held part each finger is on, along the part's own normal at the grasp site.
    middle, normal = site
    sides = {f: (1 if (p - middle).dot(normal) >= 0 else -1) for f, p in points.items()}
    opposite = "thumb" in sides and pinch_finger in sides and sides["thumb"] != sides[pinch_finger]
    return {"contacts": contacts, "all_touching": all(contacts[f]["touching"] for f in required),
            "sides": sides, "opposite_sides": opposite,
            "support_touching": sorted(f for f, c in contacts.items() if c["touching"] and f not in required),
            "opposed_on_mesh": None if opposed is None else round(opposed, 3),
            "eps_world": round(eps * scale_world, 5), "verified_on": "evaluated_mesh",
            "hand_position_world": [round(x, 5) for x in hand_world.translation]}
