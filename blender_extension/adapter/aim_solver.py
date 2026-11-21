"""point_at / touch solver (schema 1.4): aim the arm so a finger points at, or touches, a target.

At each key time the scene is evaluated as animated (with only the MotionBridge layer of this arm muted):

* the pointing finger's geometry (its base and tip) is taken in the hand bone's frame, with the finger pose
  the engine will animate (pointing gesture, or the fingers as they are);
* **point**: the hand goes along the shoulder → target line at a natural distance (elbow slightly bent) and
  turns so the finger's line passes through the target;
* **touch**: the target is a point on a surface, chosen once at the touch time (the surface nearest to the
  hand, or the skin over a bone, e.g. the character's own shoulder) and then followed in its own frame
  (object or bone). The hand turns so the finger comes in against the surface normal, and the fingertip
  (bone tip + the finger's measured radius) lands on the surface;
* the arm is solved with the analytic two-bone solver of grasp_object; the result is a local delta after the
  arm's own animation (the layer of ADR-010);
* every key is verified by applying the pose for a moment and re-evaluating the scene. Point keys measure
  the angle between the finger's line and the target; touch keys at full strength measure the finger's mesh
  against the surface (contact distance and penetration). Out-of-reach keys are reported, never forced.
"""

from __future__ import annotations

import math
from types import SimpleNamespace
from typing import Any

import bpy
from mathutils import Matrix, Quaternion, Vector
from mathutils.bvhtree import BVHTree

from ..vendor_core.motionbridge_core.errors import MBError
from .grasp_solver import _quat, _two_bone
from .look_solver import _basis_q, _set_rotation, _target_world
from .rig_inspector import armature_object

LAYER = "MB_reach"


def _rot(m: Matrix) -> Quaternion:
    return m.to_3x3().normalized().to_quaternion()


def _deforming_meshes(arm: bpy.types.Object) -> list[bpy.types.Object]:
    return [o for o in bpy.context.scene.objects if o.type == "MESH" and any(
        m.type == "ARMATURE" and m.object == arm for m in o.modifiers)]


def _dominant_groups(mesh: bpy.types.Object) -> list[str | None]:
    groups = {g.index: g.name for g in mesh.vertex_groups}
    out = []
    for v in mesh.data.vertices:
        best = max(((groups.get(g.group), g.weight) for g in v.groups), key=lambda x: x[1], default=(None, 0.0))
        out.append(best[0] if best[1] > 0.5 else None)
    return out


class Surface:
    """Evaluated surface in world space at the current frame (optionally without some bones' vertices)."""

    def __init__(self, objects: list[bpy.types.Object], exclude: set[str] | None = None,
                 dominant: dict[str, list[str | None]] | None = None) -> None:
        depsgraph = bpy.context.evaluated_depsgraph_get()
        verts: list[Vector] = []
        polys: list[tuple[int, ...]] = []
        for obj in objects:
            ev = obj.evaluated_get(depsgraph)
            me = ev.to_mesh()
            try:
                keep = None
                if exclude and dominant is not None and obj.name in dominant and len(dominant[obj.name]) == len(me.vertices):
                    keep = [g not in exclude for g in dominant[obj.name]]
                base = len(verts)
                mw = ev.matrix_world
                verts.extend(mw @ v.co for v in me.vertices)
                polys.extend(tuple(base + i for i in p.vertices) for p in me.polygons
                             if keep is None or all(keep[i] for i in p.vertices))
            finally:
                ev.to_mesh_clear()
        if not polys:
            raise MBError("INVALID_PARAMETER", "The touch target has no surface to touch.", {"reason": "no_faces"})
        self.bvh = BVHTree.FromPolygons(verts, polys)

    def nearest(self, p: Vector) -> tuple[Vector, Vector, float]:
        loc, normal, _i, dist = self.bvh.find_nearest(p)
        return loc, normal, dist


def _finger_frame(arm: bpy.types.Object, hand: str, finger_bones: list[str], rotations: dict[str, Any]
                  ) -> tuple[Vector, Vector, Matrix]:
    """Base and tip of the finger in the hand bone's frame, with the finger pose the engine will animate."""
    bones, pbs = arm.data.bones, arm.pose.bones
    hand_inv = pbs[hand].matrix.inverted()
    local: dict[str, Matrix] = {}
    for name in finger_bones:
        parent = bones[name].parent.name
        ppose = local.get(parent, hand_inv @ pbs[parent].matrix)
        pb = pbs[name]
        q = _quat(rotations[name], pb.rotation_mode) if name in rotations else _basis_q(pb)
        basis = Matrix.Translation(pb.location) @ q.to_matrix().to_4x4() @ Matrix.Diagonal((*pb.scale, 1.0))
        local[name] = ppose @ (bones[parent].matrix_local.inverted() @ bones[name].matrix_local) @ basis
    last = finger_bones[-1]
    base = local[finger_bones[0]].translation.copy()
    tip = local[last] @ Vector((0.0, bones[last].length, 0.0))
    return base, tip, local[last]


def _finger_radius(arm: bpy.types.Object, last: str) -> float:
    """Mean distance of the tip joint's skin from the bone axis, at rest (armature units)."""
    bone = arm.data.bones[last]
    head, tail = bone.head_local, bone.tail_local
    axis = (tail - head).normalized()
    to_arm = arm.matrix_world.inverted()
    dists = []
    for mesh in _deforming_meshes(arm):
        idx = mesh.vertex_groups.get(last)
        if idx is None:
            continue
        m = to_arm @ mesh.matrix_world
        for v in mesh.data.vertices:
            if any(g.group == idx.index and g.weight > 0.5 for g in v.groups):
                p = m @ v.co
                rel = p - head
                along = rel.dot(axis)
                if -0.1 * bone.length <= along <= 1.1 * bone.length:
                    dists.append((rel - axis * along).length)
    return sum(dists) / len(dists) if dists else 0.15 * bone.length


def _touch_anchor(scene, arm: bpy.types.Object, target: dict[str, Any], hand_world: Vector, exclude: set[str],
                  forward_world: Vector | None = None, shoulder_world: Vector | None = None
                  ) -> tuple[Any, Vector, Vector, str]:
    """Pick the touch point once (at the touch time): returns (frame_of(): Matrix, local point, local normal, label)."""
    if target.get("point") is not None:
        p = Vector(target["point"])
        n = (hand_world - p).normalized() if (hand_world - p).length > 1e-9 else Vector((0.0, -1.0, 0.0))
        return (lambda: Matrix.Identity(4)), p, n, "point"
    obj = bpy.data.objects.get(target.get("object", ""))
    if obj is None:
        names = sorted(o.name for o in scene.objects)[:50]
        raise MBError("INVALID_PARAMETER", f"No object named {target.get('object')!r} to touch.",
                      {"field": "payload.target.object", "reason": "object_not_found", "available": names})
    bone = target.get("bone")
    if bone:
        if obj.type != "ARMATURE" or bone not in obj.pose.bones:
            raise MBError("INVALID_PARAMETER", f"{obj.name!r} has no bone {bone!r}.", {"field": "payload.target.bone"})
        meshes = _deforming_meshes(obj)
        if not meshes:
            raise MBError("INVALID_PARAMETER", f"{obj.name!r} deforms no mesh to touch.", {"field": "payload.target"})
        dominant = {m.name: _dominant_groups(m) for m in meshes}
        surf = Surface(meshes, exclude if obj == arm else None, dominant)
        pb = obj.pose.bones[bone]
        ref = obj.matrix_world @ ((pb.head + pb.tail) / 2)
        # The skin in front of the body part (a ray from the bone toward the character's front, tilted a little
        # toward the touching side): "touch the chest" is its front, not the side face nearest to the bone (an armpit).
        loc = None
        if forward_world is not None:
            side = Vector((0.0, 0.0, 0.0))
            if shoulder_world is not None:
                side = shoulder_world - ref
                side -= forward_world * side.dot(forward_world)
                side.z = 0.0
                side = side.normalized() if side.length > 1e-9 else side
            direction = (forward_world + side * 0.35).normalized()
            hit, hit_normal, _i, _dist = surf.bvh.ray_cast(ref, direction)
            if hit is not None:
                loc, normal = hit, (hit_normal if hit_normal.dot(direction) >= 0 else -hit_normal)
        if loc is None:
            loc, normal, _d = surf.nearest(ref)
            if (loc - ref).dot(normal) < 0:  # make the normal point outward, away from the bone
                normal = -normal

        def frame() -> Matrix:
            b = obj.pose.bones[bone]
            return obj.matrix_world @ b.matrix

        m_inv = frame().inverted()
        return frame, m_inv @ loc, (m_inv.to_3x3() @ normal).normalized(), f"{obj.name}:{bone}"
    if obj.type != "MESH":
        raise MBError("INVALID_PARAMETER", f"{obj.name!r} is not a mesh; give a bone of it or a point.",
                      {"field": "payload.target"})
    surf = Surface([obj])
    loc, normal, _d = surf.nearest(hand_world)
    if (hand_world - loc).dot(normal) < 0:
        normal = -normal
    m_inv = obj.matrix_world.inverted()
    return (lambda: obj.matrix_world.copy()), m_inv @ loc, (m_inv.to_3x3() @ normal).normalized(), obj.name


def solve(request: dict[str, Any]) -> dict[str, Any]:
    arm = armature_object(request["character_id"])
    scene = bpy.context.scene
    bones, pbs = arm.data.bones, arm.pose.bones
    hand = request["hand_bone"]
    lower = bones[hand].parent
    upper = lower.parent if lower is not None else None
    if lower is None or upper is None:
        raise MBError("UNSUPPORTED_RIG", f"{hand!r} needs a forearm and an upper arm above it.",
                      {"bone": hand, "reason": "no_arm_chain"})
    chain = [upper.name, lower.name, hand]
    finger_bones = request["finger_bones"]
    rotations = request["finger_rotations"]
    mode = request["mode"]
    full_from, full_until = request.get("full_seconds") or (None, None)
    subtree = {upper.name} | {b.name for b in upper.children_recursive}
    reach = ((bones[lower.name].head_local - bones[upper.name].head_local).length +
             (bones[hand].head_local - bones[lower.name].head_local).length)
    radius = _finger_radius(arm, finger_bones[-1])
    margin = 0.15 * radius
    to_arm = arm.matrix_world.inverted()
    scale = arm.matrix_world.to_scale()[0]
    muted = []
    for b in chain:
        con = pbs[b].constraints.get(LAYER)
        if con is not None and not con.mute:
            con.mute = True
            muted.append(con)
    saved = scene.frame_current
    deltas, errors, clearance, penetration = [], [], [], []
    state = {"unreachable": 0, "max_gap": 0.0, "label": ""}
    anchor = None
    dominant: dict[str, list[str | None]] = {}

    def key(t: float, extra: float, measure: bool) -> tuple[dict[str, list[float]], float, tuple[float, float] | None]:
        """Solve one key; returns (deltas, aim/tip error, (clearance, penetration) when measured)."""
        frame = scene.frame_start + t * scene.render.fps / scene.render.fps_base
        scene.frame_set(int(math.floor(frame)), subframe=frame - math.floor(frame))
        pose = {pb.name: pb.matrix.copy() for pb in pbs}
        model = SimpleNamespace(rest={b.name: b.matrix_local.copy() for b in bones}, pose=pose,
                                rest_inv={b.name: b.matrix_local.inverted() for b in bones})
        base_h, tip_h, _last = _finger_frame(arm, hand, finger_bones, rotations)
        shoulder = pose[upper.name].translation
        q = _rot(pose[hand])
        if mode == "point":
            world, state["label"] = _target_world(scene, request["target"])
            p = to_arm @ world
            d_sh = (p - shoulder).length
            for _ in range(6):
                direction = (p - shoulder).normalized()
                dist_h = min(0.9 * reach, max(0.35 * reach, d_sh - tip_h.length - margin))
                hpos = shoulder + direction * dist_h
                base_w = hpos + q @ base_h
                q = (q @ (tip_h - base_h)).rotation_difference(p - base_w) @ q
            tip_goal = None
        else:
            frame_m, lp, ln, _lab = anchor
            fm = frame_m()
            p = to_arm @ (fm @ lp)
            normal_arm = (to_arm.to_3x3() @ (fm.to_3x3() @ ln)).normalized()
            approach = (-normal_arm * 0.6 + (p - shoulder).normalized() * 0.4).normalized()
            for _ in range(4):
                q = (q @ (tip_h - base_h)).rotation_difference(approach) @ q
            tip_goal = p + normal_arm * (radius + extra)
            hpos = tip_goal - q @ tip_h
        gap = (hpos - shoulder).length - 0.995 * reach
        if gap > 0:
            if not measure or t in request["times"]:
                state["unreachable"] += 1
                state["max_gap"] = max(state["max_gap"], gap * scale)
            hpos = shoulder + (hpos - shoulder).normalized() * 0.995 * reach
        solved = _two_bone(arm, model, chain, Matrix.Translation(hpos) @ q.to_matrix().to_4x4())
        d = {b: list(_basis_q(pbs[b]).inverted() @ solved[b]) for b in chain}
        # verify on the evaluated pose: the arm layer + the finger pose, for a moment
        kept = {b: (pbs[b].rotation_quaternion.copy(), pbs[b].rotation_euler.copy(), tuple(pbs[b].rotation_axis_angle))
                for b in chain + finger_bones}
        measured = None
        try:
            for b in chain:
                _set_rotation(pbs[b], _basis_q(pbs[b]) @ Quaternion(d[b]))
            for b in finger_bones:
                if b in rotations:
                    _set_rotation(pbs[b], _quat(rotations[b], pbs[b].rotation_mode))
            bpy.context.view_layer.update()
            first, last = pbs[finger_bones[0]], pbs[finger_bones[-1]]
            if mode == "point":
                world, _l = _target_world(scene, request["target"])
                pt = to_arm @ world
                err = math.degrees((last.tail - first.head).angle(pt - first.head))
            else:
                err = ((last.tail - tip_goal).length) * scale
                if measure:
                    measured = _contact(arm, anchor, request["target"], finger_bones[-1], dominant, subtree,
                                        radius * scale)
        finally:
            for b, (qq, e, aa) in kept.items():
                pbs[b].rotation_quaternion, pbs[b].rotation_euler, pbs[b].rotation_axis_angle = qq, e, aa
            bpy.context.view_layer.update()
        return d, err, measured

    finger_len = sum(bones[b].length for b in finger_bones) * scale
    eps = 0.03 * finger_len
    extra = 0.0
    calibration = []
    try:
        if mode == "touch":
            t0 = float(request["touch_seconds"])
            f0 = scene.frame_start + t0 * scene.render.fps / scene.render.fps_base
            scene.frame_set(int(math.floor(f0)), subframe=f0 - math.floor(f0))
            hand_world = arm.matrix_world @ pbs[hand].head
            forward_world = (arm.matrix_world.to_3x3() @ Vector(request.get("forward") or (0.0, -1.0, 0.0))).normalized()
            anchor = _touch_anchor(scene, arm, request["target"], hand_world, subtree, forward_world,
                                   arm.matrix_world @ pbs[upper.name].head)
            state["label"] = anchor[3]
            dominant = {m.name: _dominant_groups(m) for m in _deforming_meshes(arm)}
            # Calibrate on the meshes at the touch time: slide the hand along the surface normal until the finger's
            # skin just touches (no gap, nothing sunk in). The bone radius alone is wrong for a finger that comes in
            # at an angle or has a flat tip.
            for _ in range(5):
                _d, _e, m = key(t0, extra, True)
                gap_or_depth = m[0] if m[1] <= 0 else -m[1]
                calibration.append(round(gap_or_depth, 6))
                if abs(gap_or_depth) <= 0.15 * eps:
                    break
                extra -= gap_or_depth / scale
            state["unreachable"] = 0
            state["max_gap"] = 0.0
        for t in request["times"]:
            full = full_from is not None and full_from - 1e-6 <= t <= full_until + 1e-6
            d, err, m = key(t, extra, mode == "touch" and full)
            deltas.append(d)
            errors.append(err)
            if m is not None:
                clearance.append(m[0])
                penetration.append(m[1])
    finally:
        for con in muted:
            con.mute = False
        scene.frame_set(saved)
    report: dict[str, Any] = {"unreachable_keys": state["unreachable"], "max_gap": round(state["max_gap"], 5),
                              "measured_on": "evaluated_pose", "finger_radius": round(radius * scale, 5)}
    if mode == "point":
        report["max_aim_error_deg"] = round(max(errors, default=0.0), 3)
    else:
        report.update({"max_tip_error": round(max(errors, default=0.0), 5), "contact_eps": round(eps, 5),
                       "contact_distance": round(max(clearance, default=0.0), 5),
                       "penetration": round(max(penetration, default=0.0), 5),
                       "calibration": calibration,
                       "touching": bool(clearance) and max(clearance) <= eps and max(penetration, default=0.0) <= eps})
    return {"chain": chain, "rotation_modes": {b: pbs[b].rotation_mode for b in chain}, "deltas": deltas,
            "target_label": state["label"], "report": report}


def _contact(arm, anchor, target, last: str, dominant, subtree, radius: float) -> tuple[float, float]:
    """Finger skin vs the target surface at this frame: (closest distance, deepest penetration), world units."""
    frame_m, lp, ln, _lab = anchor
    fm = frame_m()
    p = fm @ lp
    n = (fm.to_3x3() @ ln).normalized()
    obj = bpy.data.objects.get(target.get("object", "")) if target.get("object") else None
    surf = None
    if obj is not None:
        if target.get("bone"):
            meshes = _deforming_meshes(obj)
            surf = Surface(meshes, subtree if obj == arm else None, {m.name: _dominant_groups(m) for m in meshes})
        else:
            surf = Surface([obj])
    depsgraph = bpy.context.evaluated_depsgraph_get()
    best, deepest = 1e9, 0.0  # clearance of the skin outside the surface, depth of the skin inside it
    for mesh in _deforming_meshes(arm):
        groups = dominant.get(mesh.name)
        if not groups:
            continue
        ev = mesh.evaluated_get(depsgraph)
        me = ev.to_mesh()
        try:
            if len(me.vertices) != len(groups):
                continue
            mw = ev.matrix_world
            for i, g in enumerate(groups):
                if g != last:
                    continue
                v = mw @ me.vertices[i].co
                if (v - p).length > 4 * radius:  # only the fingertip around the contact point
                    continue
                if surf is not None:
                    loc, normal, dist = surf.nearest(v)
                    # the face's own normal (mesh winding points outward); orienting it by the contact normal is
                    # ambiguous on side faces near an edge
                    if (v - loc).dot(normal) < 0:  # behind the surface: inside the target
                        deepest = max(deepest, dist)
                    else:
                        best = min(best, dist)
                else:
                    signed = (v - p).dot(n)
                    if signed < 0:
                        deepest = max(deepest, -signed)
                    else:
                        best = min(best, signed)
        finally:
            ev.to_mesh_clear()
    return (0.0 if deepest > 0 else best), deepest
