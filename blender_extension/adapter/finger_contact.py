"""Finger contact controls (schema 1.20): close fingers until they touch, and check a hold.

The agent places the hand (move_arm, palm_on); these functions do the part an agent cannot see:

* ``close``: at one time, with the hand where the animation has it, each requested finger closes from open until it
  touches the object's mesh (or crosses it between two steps: thin shells), or touches the character's own body, or
  reaches the curl the agent allows. The thumb's opposition is the agent's, or the one whose contact best opposes
  the other contacts. The result is measured on the deformed mesh: per finger the curl, the gap to the surface and
  what stopped it; the palm's gap; whether the contacts can hold the object (two of them push from opposite sides).
* ``check_hold``: at one time, as animated, which parts touch the object and whether they hold it.

Everything is measured like grasp_object: the skinned finger vertices in the hand bone's frame against a BVH of the
object in its local space (armature units).
"""

from __future__ import annotations

import math
import time
from typing import Any

import bpy
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

from ..vendor_core.motionbridge_core.errors import MBError
from .grasp_solver import OPPOSITIONS, BodyShape, HandModel, ObjectShape
from .meshgeom import inside_depth
from .rig_inspector import armature_object

STEPS = 30
OPPOSED_DOT = -0.3  # two contacts hold when their surface normals point this much against each other


def _frame_at(seconds: float) -> float:
    scene = bpy.context.scene
    return scene.frame_start + float(seconds) * scene.render.fps / scene.render.fps_base


def _set(frame: float) -> None:
    bpy.context.scene.frame_set(int(math.floor(frame)), subframe=frame - math.floor(frame))


def _object(name: str) -> bpy.types.Object:
    obj = bpy.data.objects.get(name)
    if obj is None or obj.type != "MESH":
        meshes = sorted(o.name for o in bpy.context.scene.objects if o.type == "MESH")[:50]
        raise MBError("INVALID_PARAMETER", f"No mesh object named {name!r}.",
                      {"field": "payload.object", "reason": "object_not_found", "available": meshes})
    return obj


class _Hand:
    """The hand at the current frame against one object: finger sweeps, palm face, measurements."""

    def __init__(self, request: dict[str, Any], arm: bpy.types.Object, obj: bpy.types.Object) -> None:
        self.arm, self.obj = arm, obj
        self.fingers: dict[str, list[str]] = request["fingers"]
        self.hand = request["hand_bone"]
        self.model = HandModel(arm, self.hand, self.fingers, request["finger_pose"])
        self.shape = ObjectShape(arm, obj)
        bones = arm.data.bones
        longs = [f for f in self.fingers if f != "thumb"]
        ref = "index" if "index" in self.fingers else (longs[0] if longs else "thumb")
        self.finger_len = sum(bones[b].length for b in self.fingers[ref])
        self.eps = 0.012 * self.finger_len
        self.scale_world = arm.matrix_world.to_scale()[0]
        # hand frame -> object local (scaled): every finger / palm point is measured there
        self.inv = self.shape.to_arm.inverted() @ self.model.pose[self.hand]
        upper = bones[self.hand].parent.parent if bones[self.hand].parent is not None else None
        self.body = BodyShape(arm, self.model, upper.name) if upper is not None else None
        # the palm's face: palm vertices on the palm-normal side of the hand
        n_arm = Vector(request.get("palm_normal") or (0.0, 0.0, -1.0))
        self.palm_n = (self.model.rest_inv[self.hand].to_3x3() @ n_arm).normalized()
        palm = self.model.palm
        self.palm_face: list[Vector] = []
        if palm:
            c = sum(palm, Vector()) / len(palm)
            proj = [(p - c).dot(self.palm_n) for p in palm]
            top = max(proj)
            self.palm_face = [p for p, d in zip(palm, proj) if d >= 0.5 * top]
        # schema 1.24: the other objects near the hand (a table under the cup): a closing finger stops at them too
        self.others: list[tuple[str, ObjectShape, Matrix]] = []
        from .aim_solver import _deforming_meshes
        own = set(_deforming_meshes(arm))
        hand_w = arm.matrix_world @ self.model.pose[self.hand]
        centre = hand_w.translation
        radius = 2.5 * self.finger_len * self.scale_world
        for ob in bpy.context.scene.objects:
            if ob.type != "MESH" or ob == obj or ob in own or ob.get("motionbridge_owned") or ob.hide_get() \
                    or not ob.visible_get():
                continue
            corners = [ob.matrix_world @ Vector(c) for c in ob.bound_box]
            lo = Vector(tuple(min(c[i] for c in corners) for i in range(3)))
            hi = Vector(tuple(max(c[i] for c in corners) for i in range(3)))
            gap = Vector(tuple(max(lo[i] - centre[i], 0.0, centre[i] - hi[i]) for i in range(3))).length
            if gap > radius:
                continue
            try:
                shape = ObjectShape(arm, ob)
            except MBError:
                continue
            self.others.append((ob.name, shape, shape.to_arm.inverted() @ self.model.pose[self.hand]))

    # -- measuring -----------------------------------------------------------------------------------------------
    def _nearest(self, points_hand: list[Vector]) -> tuple[float, Vector | None, Vector | None]:
        best, normal, where = 1e9, None, None
        for p in points_hand:
            d, n = self.shape.nearest(self.inv @ p)
            if d < best:
                best, normal, where = d, n, p
        return best, normal, where

    def _sweep(self, finger: str, opposition: float, top: float, coarse: bool, lo: float = 0.0) -> list[tuple[float, list[Vector]]]:
        out = []
        for i in range(STEPS + 1):
            c = lo + (top - lo) * i / STEPS
            pm = self.model.fk(self.model.rotations({finger: c}, opposition))
            out.append((c, self.model.finger_points(finger, pm, coarse)))
        return out

    def _first(self, sweep: list[tuple[float, list[Vector]]]) -> dict[str, Any]:
        """Where a finger closing along ``sweep`` first meets the object or the body."""
        prev_o = prev_b = None
        prev_x: dict[str, list[Vector]] = {}
        to_arm = self.model.pose[self.hand]
        for step, (c, pts) in enumerate(sweep):
            local = [self.inv @ p for p in pts]
            d_obj = min(self.shape.nearest(p)[0] for p in local)
            crossed = prev_o is not None and any(self.shape.crossed(a, b) for a, b in zip(prev_o, local))
            if step == 0 and d_obj <= self.eps:
                # already on the surface with the finger open: touching (curl stays open), or really inside it
                depth = self._inside(local)
                if depth > 0:
                    return {"step": 0, "curl": c, "by": "object", "start_inside": True, "depth": round(depth, 5)}
                return {"step": 0, "curl": c, "by": "object", "at_open": True}
            if crossed or d_obj <= self.eps:
                return {"step": step, "curl": c, "by": "object"}
            for name, shape, inv in self.others:  # another object in the way: the finger stops at it
                lx = [inv @ p for p in pts]
                d_x = min(shape.nearest(p)[0] for p in lx)
                if step == 0:
                    if d_x <= self.eps:
                        depth = inside_depth(shape.bvh, lx, self.eps * 0.5) * self.scale_world
                        if depth > 0:
                            return {"step": 0, "curl": c, "by": name, "start_inside": True, "depth": round(depth, 5)}
                elif d_x <= self.eps or any(shape.crossed(a, b) for a, b in zip(prev_x[name], lx)):
                    return {"step": step, "curl": c, "by": name}
                prev_x[name] = lx
            if self.body is not None:
                mapped = [to_arm @ p for p in pts[::2]]
                d_b = min(self.body.nearest(p)[0] for p in mapped)
                crossed_b = prev_b is not None and any(self.body.crossed(a, b) for a, b in zip(prev_b, mapped))
                if step > 0 and (d_b <= self.eps or crossed_b):
                    return {"step": step, "curl": c, "by": "body"}
                prev_b = mapped
            prev_o = local
        return {"step": len(sweep) - 1, "curl": sweep[-1][0], "by": "max_curl"}

    def _inside(self, local: list[Vector]) -> float:
        """How deep the deepest of these points (object space) is under the surface, in world units, counting only
        more than half the contact distance (0: none)."""
        return inside_depth(self.shape.bvh, local, self.eps * 0.5) * self.scale_world

    def _refine(self, finger: str, opposition: float, lo: float, hi: float, by: str) -> float:
        """The largest curl in [lo, hi] that stays clear of what stopped the finger (full vertices)."""
        to_arm = self.model.pose[self.hand]

        def clear(c_from: float, c_to: float) -> bool:
            a = self.model.finger_points(finger, self.model.fk(self.model.rotations({finger: c_from}, opposition)), False)
            b = self.model.finger_points(finger, self.model.fk(self.model.rotations({finger: c_to}, opposition)), False)
            if by == "body" and self.body is not None:
                bb = [to_arm @ p for p in b]
                aa = [to_arm @ p for p in a]
                return min(self.body.nearest(p)[0] for p in bb) > self.eps * 0.5 and \
                    not any(self.body.crossed(x, y) for x, y in zip(aa[::2], bb[::2]))
            shape, inv = self.shape, self.inv
            for name, sh_, inv_ in self.others:
                if name == by:
                    shape, inv = sh_, inv_
            la, lb = [inv @ p for p in a], [inv @ p for p in b]
            return min(shape.nearest(p)[0] for p in lb) > self.eps * 0.5 and \
                not any(shape.crossed(x, y) for x, y in zip(la, lb))

        for _ in range(8):
            mid = (lo + hi) / 2
            if clear(lo, mid):
                lo = mid
            else:
                hi = mid
        return lo

    def measure(self, curls: dict[str, float] | None, opposition: float | None) -> dict[str, Any]:
        """Every finger and the palm against the object, on the posed mesh (skinned like Blender's Armature
        modifier). ``curls`` None: the fingers as the scene has them now."""
        pm = self.model.fk(self.model.rotations(curls, opposition)) if curls is not None else self.model.fk({})
        parts: dict[str, dict[str, Any]] = {}
        normals: dict[str, Vector] = {}
        to_world = (self.arm.matrix_world @ self.shape.to_arm).to_3x3().normalized()
        items = [(f, self.model.finger_points(f, pm, False)) for f in self.fingers]
        if self.palm_face:
            items.append(("palm", self.palm_face))
        for name, pts in items:
            d, n, _w = self._nearest(pts)
            parts[name] = {"gap": round(d * self.scale_world, 5), "touching": d <= self.eps * 1.5}
            if n is not None and d <= self.eps * 1.5:
                normals[name] = n
                # which way the surface it touches faces (world): a thumb on a cup's top reads up, fingers on its
                # side read sideways, and those two do not hold
                parts[name]["surface_faces"] = [round(c, 3) for c in (to_world @ n).normalized()]
        pairs = [(a, b, normals[a].dot(normals[b])) for i, a in enumerate(normals) for b in list(normals)[i + 1:]]
        opposed = sorted(((a, b, round(dot, 3)) for a, b, dot in pairs if dot < OPPOSED_DOT), key=lambda x: x[2])
        touching = sorted(k for k, v in parts.items() if v["touching"])
        holds = bool(opposed)
        # schema 1.25: the thumb against the long fingers (a palm and fingers can hold with the thumb on top, which
        # is not how a hand holds a cup): the most opposed pair, and whether it opposes
        t_dots = [normals["thumb"].dot(normals[f]) for f in normals if "thumb" in normals and f not in ("thumb", "palm")]
        thumb_vs = round(min(t_dots), 3) if t_dots else None
        why = None
        if not holds:
            why = ("nothing_touches" if not touching else "one_contact" if len(touching) == 1 else "contacts_same_side")
        return {"parts": parts, "touching": touching, "holds": holds,
                "opposed_pairs": [[a, b, dot] for a, b, dot in opposed[:4]], "why_not": why,
                "thumb_vs_fingers": thumb_vs,
                "eps_world": round(self.eps * 1.5 * self.scale_world, 5)}

    def palm_to_object(self) -> dict[str, Any] | None:
        """The nearest point of the object to the palm face, in world space, and the palm's gap to it."""
        if not self.palm_face:
            return None
        best, where_obj, where_palm = 1e9, None, None
        for p in self.palm_face:
            q = self.inv @ p
            loc, _n, _i, d = self.shape.bvh.find_nearest(q)
            if loc is not None and d < best:
                best, where_obj, where_palm = d, loc, p
        if where_obj is None:
            return None
        to_world = self.arm.matrix_world @ self.shape.to_arm
        hand_world = self.arm.matrix_world @ self.model.pose[self.hand]
        a, b = hand_world @ where_palm, to_world @ where_obj
        return {"gap": round(best * self.scale_world, 5), "palm_point": [round(x, 5) for x in a],
                "object_point": [round(x, 5) for x in b]}


def close(request: dict[str, Any]) -> dict[str, Any]:
    started = time.time()
    arm = armature_object(request["character_id"])
    obj = _object(request["object"])
    scene = bpy.context.scene
    saved = scene.frame_current
    try:
        _set(_frame_at(request["seconds"]))
        hand = _Hand(request, arm, obj)
        wanted: dict[str, dict[str, Any]] = request["targets"]  # finger -> {max_curl}
        if hand.palm_face:
            sample = hand.palm_face[::3]
            inside = [p for p in sample if hand._inside([hand.inv @ p]) > 0]
            if len(inside) > max(2, len(sample) // 4):
                info = hand.palm_to_object() or {}
                raise MBError("INVALID_PARAMETER", f"The palm is inside {obj.name!r} at this time: the fingers cannot "
                              "close around it from there.",
                              {"field": "payload.seconds", "reason": "palm_inside_object", "palm": info,
                               "action": "move the hand out first (move_arm key palm_on with a gap), then close"})
        opp_given = request.get("thumb_opposition")
        # schema 1.25: the thumb swings round the object with its opposition, so it is searched finely (a coarse
        # step jumps from over the rim to inside it and misses the far side)
        candidates = [float(opp_given)] if opp_given is not None else [i / 20 for i in range(21)]
        results: dict[str, dict[str, Any]] = {}
        refused: list[dict[str, Any]] = []
        for f in [x for x in wanted if x != "thumb"]:
            top = float(wanted[f].get("max_curl", 1.0))
            first = hand._first(hand._sweep(f, candidates[0], top, True))
            if first.get("start_inside"):
                refused.append({"finger": f, "reason": "finger_inside_object", "depth": first.get("depth"),
                                "object": obj.name if first["by"] == "object" else first["by"]})
                continue
            curl = first["curl"]
            if first["by"] != "max_curl" and first["step"] > 0:
                lo = top * (first["step"] - 1) / STEPS
                curl = hand._refine(f, candidates[0], lo, first["curl"], first["by"])
            results[f] = {"curl": curl, "stopped_by": first["by"]}
        opposition = candidates[0]
        if "thumb" in wanted:
            top = float(wanted["thumb"].get("max_curl", 1.0))
            best = None
            depths = {}
            for opp in candidates:
                first = hand._first(hand._sweep("thumb", opp, top, True))
                if first.get("start_inside"):
                    depths[str(opp)] = first.get("depth")
                    continue
                curl = first["curl"]
                if first["by"] != "max_curl" and first["step"] > 0:
                    lo = top * (first["step"] - 1) / STEPS
                    curl = hand._refine("thumb", opp, lo, first["curl"], first["by"])
                curls = {k: v["curl"] for k, v in results.items()}
                curls["thumb"] = curl
                m = hand.measure(curls, opp)
                # the opposition that touches and opposes the others most (a hold), else the one that touches
                tv = m.get("thumb_vs_fingers")
                score = (0 if tv is not None and tv < OPPOSED_DOT else 1, 0 if m["holds"] else 1,
                         0 if first["by"] == "object" else 1, tv if tv is not None else 1.0,
                         m["opposed_pairs"][0][2] if m["opposed_pairs"] else 0.0, m["parts"]["thumb"]["gap"])
                if best is None or score < best[0]:
                    best = (score, opp, curl, first["by"])
            if best is None:
                refused.append({"finger": "thumb", "reason": "finger_inside_object", "depth_by_opposition": depths})
            else:
                opposition = best[1]
                results["thumb"] = {"curl": best[2], "stopped_by": best[3]}
        if refused:
            into = sorted({r.get("object") or obj.name for r in refused})
            raise MBError("INVALID_PARAMETER", f"{', '.join(r['finger'] for r in refused)} already inside "
                          f"{', '.join(repr(x) for x in into)} with the hand open at this time.",
                          {"field": "payload.seconds", "reason": "finger_inside_object",
                           "fingers": [r["finger"] for r in refused], "inside": refused, "palm": hand.palm_to_object(),
                           "action": "move the hand back from the object (move_arm key palm_on with a gap), then close"})
        curls = {f: round(v["curl"], 4) for f, v in results.items()}
        m = hand.measure(curls, opposition)
        for f, v in results.items():
            v.update(m["parts"].get(f, {}))
            v["curl"] = curls[f]
        report = {"fingers": results, "palm": m["parts"].get("palm"), "touching": m["touching"], "holds": m["holds"],
                  "opposed_pairs": m["opposed_pairs"], "why_not": m["why_not"], "eps_world": m["eps_world"],
                  **({"thumb_opposes_fingers": m["thumb_vs_fingers"] is not None
                      and m["thumb_vs_fingers"] < OPPOSED_DOT, "thumb_vs_fingers_dot": m["thumb_vs_fingers"]}
                     if "thumb" in results else {}),
                  "palm_to_object": hand.palm_to_object(), "verified_on": "skinned_mesh",
                  "other_objects_checked": [n for n, _s, _i in hand.others],
                  "elapsed_s": round(time.time() - started, 3)}
        return {"curls": curls, "opposition": round(opposition, 4), "report": report}
    finally:
        scene.frame_set(saved)


def check_hold(request: dict[str, Any]) -> dict[str, Any]:
    """Which parts of the hand touch the object at a time, as animated, and whether they hold it."""
    arm = armature_object(request["character_id"])
    obj = _object(request["object"])
    scene = bpy.context.scene
    saved = scene.frame_current
    try:
        _set(_frame_at(request["seconds"]))
        hand = _Hand(request, arm, obj)
        m = hand.measure(None, None)
        m["palm_to_object"] = hand.palm_to_object()
        # schema 1.24: the object turns with the hand: its tilt from how it stands now, over the hold as animated
        hb = request["hand_bone"]
        h0 = arm.matrix_world @ arm.pose.bones[hb].matrix
        rel_r = h0.to_3x3().normalized().inverted() @ obj.matrix_world.to_3x3().normalized()
        up_l = (obj.matrix_world.to_3x3().normalized().inverted() @ Vector((0.0, 0.0, 1.0))).normalized()
        f0 = _frame_at(request["seconds"])
        f1 = _frame_at(request["release_seconds"]) if request.get("release_seconds") is not None \
            else float(scene.frame_end)
        worst = (0.0, request["seconds"])
        fr = math.floor(f0) + 1
        while fr <= f1:
            _set(float(fr))
            hm = (arm.matrix_world @ arm.pose.bones[hb].matrix).to_3x3().normalized()
            ang = math.degrees(((hm @ rel_r) @ up_l).angle(Vector((0.0, 0.0, 1.0)), 0.0))
            if ang > worst[0]:
                worst = (ang, (fr - scene.frame_start) * scene.render.fps_base / scene.render.fps)
            fr += 1
        m["tilt"] = {"max_deg": round(worst[0], 1), "at": round(worst[1], 4)}
        _set(_frame_at(request["seconds"]))
        if request.get("release_seconds") is not None:
            hand_hold = arm.matrix_world @ arm.pose.bones[request["hand_bone"]].matrix
            in_hand = hand_hold.inverted() @ obj.matrix_world
            _set(_frame_at(request["release_seconds"]))
            hand_rel = arm.matrix_world @ arm.pose.bones[request["hand_bone"]].matrix
            m["release"] = _release_check(arm, obj, hand_rel @ in_hand)
        return m
    finally:
        scene.frame_set(saved)


def _release_check(arm: bpy.types.Object, obj: bpy.types.Object, world: Matrix) -> dict[str, Any]:
    """Where the object will be when the hand lets go (carried there by the hand): how deep it is in other objects
    of the scene (a cup put down into the table), and how far it would have to fall (nothing simulates the fall)."""
    dg = bpy.context.evaluated_depsgraph_get()
    ev = obj.evaluated_get(dg)
    me = ev.to_mesh()
    try:
        verts = [world @ v.co for v in me.vertices]
    finally:
        ev.to_mesh_clear()
    skip = {obj.name} | {o.name for o in bpy.context.scene.objects if o.type == "MESH" and any(
        md.type == "ARMATURE" and md.object == arm for md in o.modifiers)}
    into: list[dict[str, Any]] = []
    below = 1e9
    low = min(verts, key=lambda v: v.z) if verts else None
    for other in bpy.context.scene.objects:
        if other.type != "MESH" or other.name in skip or other.hide_get() or other.get("motionbridge_owned"):
            continue
        eo = other.evaluated_get(dg)
        om = eo.to_mesh()
        try:
            ov = [eo.matrix_world @ v.co for v in om.vertices]
            if not ov or not om.polygons:
                continue
            bvh = BVHTree.FromPolygons(ov, [p.vertices[:] for p in om.polygons])
        finally:
            eo.to_mesh_clear()
        deepest = inside_depth(bvh, verts[::max(1, len(verts) // 300)], 1e-4)
        if deepest > 0:
            into.append({"object": other.name, "depth": round(deepest, 5)})
        if low is not None:
            h = bvh.ray_cast(low + Vector((0.0, 0.0, 1e-4)), Vector((0.0, 0.0, -1.0)))
            if h[0] is not None:
                below = min(below, (low - h[0]).length)
    return {"into": sorted(into, key=lambda x: -x["depth"]),
            "fall": None if below >= 1e9 else round(below, 5),
            "position": [round(c, 5) for c in world.translation]}


def palm_offset(request: dict[str, Any]) -> dict[str, Any]:
    """Where the palm's face is relative to the hand bone at rest (bone-local, armature units), and its normal:
    move_arm palm_on puts that point against an object."""
    arm = armature_object(request["character_id"])
    model = HandModel(arm, request["hand_bone"], request["fingers"], request["finger_pose"])
    bones = arm.data.bones
    n_arm = Vector(request.get("palm_normal") or (0.0, 0.0, -1.0))
    rest = bones[request["hand_bone"]].matrix_local
    n_local = (rest.inverted().to_3x3() @ n_arm).normalized()
    # palm vertices at rest (not as posed now): skin with the rest pose
    pts = [rest.inverted() @ co for co, ws in _palm_rest(model)]
    if not pts:
        raise MBError("UNSUPPORTED_RIG", "No palm vertices (weighted to the hand bone) to put against an object.",
                      {"bone": request["hand_bone"], "reason": "no_palm_vertices"})
    c = sum(pts, Vector()) / len(pts)
    top = max((p - c).dot(n_local) for p in pts)
    face = [p for p in pts if (p - c).dot(n_local) >= 0.5 * top]
    fc = sum(face, Vector()) / len(face)
    return {"offset": list(fc), "normal": list(n_local)}


def _palm_rest(model: HandModel) -> list[tuple[Vector, Any]]:
    arm, hand = model.arm, model.hand
    out = []
    to_arm = {}
    for mesh in model.meshes:
        groups = {g.index: g.name for g in mesh.vertex_groups}
        to_arm[mesh.name] = arm.matrix_world.inverted() @ mesh.matrix_world
        for v in mesh.data.vertices:
            ws = [(groups.get(g.group), g.weight) for g in v.groups if g.weight > 1e-4]
            if not ws:
                continue
            total = sum(w for _n, w in ws)
            dom, dw = max(ws, key=lambda x: x[1])
            if dom == hand and dw / total > 0.6:
                out.append((to_arm[mesh.name] @ v.co, None))
    return out


__all__ = ["close", "check_hold", "palm_offset"]
