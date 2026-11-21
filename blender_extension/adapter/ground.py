"""Ground and foot geometry for walk (schema 1.9).

* ``foot_points``: where the sole of each foot is, measured on the character's own deformed mesh (the vertices the
  foot and toe bones carry): the back of the heel, the ball (where the heel rolls up), the tip of the toes and the
  middle of the sole, all at the sole's height. Kept in the foot bone's frame, so they follow the foot anywhere.
  Without a skinned mesh they come from the bones (reported as ``bones``).
* ``Ground``: the top of the scene objects the agent names (armature space). ``probe`` looks straight down from a
  given height; ``place`` decides how a foot rests there: on a smooth surface the sole lies on its plane (a ramp tilts
  the foot); across an edge (a stair) the foot rests flat on the highest point under it. A foot is supported where the
  ground is within a small tolerance of its sole: less than two of heel, middle and ball supported is a foot off an
  edge.
"""

from __future__ import annotations

import math
from typing import Any

import bpy
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

from ..vendor_core.motionbridge_core.errors import MBError
from . import limb
from .aim_solver import _deforming_meshes, _dominant_groups

SOLE_POINTS = ("heel", "mid", "ball", "toe")
PROBES = ("heel", "mid", "ball")  # where the foot carries weight (the toes may hang over an edge)


def _flat(v: Vector, up: Vector) -> Vector:
    return v - up * v.dot(up)


def foot_points(arm, legs: dict[str, list[str]], up: Vector, fwd: Vector) -> tuple[dict[str, dict[str, Vector]],
                                                                                  dict[str, str]]:
    """Per side, the sole points in the foot bone's pose frame at the current frame, and where they came from
    ("mesh", or "bones" when no skinned vertices follow that foot: the toe tip is then only an estimate)."""
    pbs, bones = arm.pose.bones, arm.data.bones
    mw_inv = arm.matrix_world.inverted()
    owner: dict[str, str] = {}
    for side, (_t, _s, foot) in legs.items():
        for name in [foot] + [b.name for b in bones[foot].children_recursive]:
            owner[name] = side
    verts: dict[str, list[Vector]] = {side: [] for side in legs}
    depsgraph = bpy.context.evaluated_depsgraph_get()
    for mesh in _deforming_meshes(arm):
        dom = _dominant_groups(mesh)
        if not any(g in owner for g in dom):
            continue
        ev = mesh.evaluated_get(depsgraph)
        me = ev.to_mesh()
        try:
            if len(me.vertices) != len(dom):
                continue
            to_arm = mw_inv @ ev.matrix_world
            for v, g in zip(me.vertices, dom):
                if g in owner:
                    verts[owner[g]].append(to_arm @ v.co)
        finally:
            ev.to_mesh_clear()
    out: dict[str, dict[str, Vector]] = {}
    source: dict[str, str] = {}
    for side, (_t, _s, foot) in legs.items():
        ankle = pbs[foot].head.copy()
        toe = limb.toe_position(arm, limb.toe_point(arm, foot))
        ff = limb.front(ankle, toe, up, fwd)
        lat = up.cross(ff)
        ball_d = (toe - ankle).dot(ff)
        vs = verts[side]
        source[side] = "mesh" if len(vs) >= 8 else "bones"
        if len(vs) >= 8:
            sole = min(v.dot(up) for v in vs)
            along = [(v - ankle).dot(ff) for v in vs]
            heel_d, toe_d = min(along), max(along)
            side_d = sum((v - ankle).dot(lat) for v in vs) / len(vs)
        else:
            sole = min(ankle.dot(up), toe.dot(up))
            heel_d, toe_d, side_d = -0.25 * abs(ball_d), 1.3 * ball_d, 0.0
        base = _flat(ankle, up) + up * sole + lat * side_d

        def at(d: float) -> Vector:
            return base + ff * d

        pts = {"heel": at(heel_d), "ball": at(ball_d), "toe": at(toe_d)}
        pts["mid"] = (pts["heel"] + pts["ball"]) * 0.5
        inv = pbs[foot].matrix.inverted()
        out[side] = {k: inv @ v for k, v in pts.items()}
        out[side]["ankle"] = inv @ ankle
    return out, source


class Ground:
    """The top of the named objects, as one BVH in armature space (read at the walk's start frame)."""

    def __init__(self, arm, names: list[str]) -> None:
        depsgraph = bpy.context.evaluated_depsgraph_get()
        mw_inv = arm.matrix_world.inverted()
        verts: list[Vector] = []
        polys: list[tuple[int, ...]] = []
        for name in names:
            obj = bpy.data.objects.get(name)
            if obj is None or obj.name not in bpy.context.scene.objects:
                raise MBError("INVALID_PARAMETER", f"Ground object {name!r} is not in the scene.",
                              {"field": "payload.ground_objects", "object": name})
            if obj.type != "MESH":
                raise MBError("INVALID_PARAMETER", f"Ground object {name!r} is not a mesh.",
                              {"field": "payload.ground_objects", "object": name, "type": obj.type})
            ev = obj.evaluated_get(depsgraph)
            me = ev.to_mesh()
            try:
                base = len(verts)
                to_arm = mw_inv @ ev.matrix_world
                verts.extend(to_arm @ v.co for v in me.vertices)
                polys.extend(tuple(base + i for i in p.vertices) for p in me.polygons)
            finally:
                ev.to_mesh_clear()
        if not polys:
            raise MBError("INVALID_PARAMETER", "The ground objects have no faces to stand on.",
                          {"field": "payload.ground_objects"})
        self.bvh = BVHTree.FromPolygons(verts, polys)

    def probe(self, p: Vector, top: float, up: Vector) -> tuple[float, Vector] | None:
        """(height along up, normal) of the first ground straight below ``p`` seen from height ``top``."""
        origin = _flat(p, up) + up * top
        loc, normal, _i, _d = self.bvh.ray_cast(origin, -up)
        if loc is None:
            return None
        n = normal.normalized()
        if n.dot(up) < 0:
            n = -n
        return loc.dot(up), n

    def place(self, pts: dict[str, Vector], top: float, up: Vector, tol: float) -> dict[str, Any] | None:
        """How a foot whose sole points are ``pts`` rests on the ground: ``height`` of the ground under the middle of
        the sole, ``normal`` of the plane it lies on, ``supported`` points, ``edge`` (resting across an edge).
        None when there is no ground under it at all."""
        hits = {k: self.probe(pts[k], top, up) for k in PROBES}
        if all(h is None for h in hits.values()):
            return None
        mid = hits["mid"]
        if mid is not None and mid[1].dot(up) > 1e-3:
            h0, n = mid

            def plane(p: Vector) -> float:
                return h0 - _flat(p - pts["mid"], up).dot(n) / n.dot(up)

            if all(h is None or h[0] <= plane(pts[k]) + tol for k, h in hits.items()):
                sup = [k for k, h in hits.items() if h is not None and h[0] >= plane(pts[k]) - tol]
                return {"height": h0, "normal": n, "supported": sup, "edge": False}
        top_h = max(h[0] for h in hits.values() if h is not None)
        sup = [k for k, h in hits.items() if h is not None and h[0] >= top_h - tol]
        return {"height": top_h, "normal": up.copy(), "supported": sup, "edge": True}


def tilt(n0: Vector, n: Vector, about: Vector) -> Matrix:
    """The rotation taking the ground normal ``n0`` to ``n``, about a point."""
    q = n0.rotation_difference(n)
    if q.angle < 1e-9:
        return Matrix.Identity(4)
    return Matrix.Translation(about) @ q.to_matrix().to_4x4() @ Matrix.Translation(-about)


def slope_deg(n: Vector, up: Vector) -> float:
    return math.degrees(math.acos(max(-1.0, min(1.0, n.normalized().dot(up)))))


__all__ = ["SOLE_POINTS", "PROBES", "foot_points", "Ground", "tilt", "slope_deg"]
